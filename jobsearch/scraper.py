from __future__ import annotations

import json
import re
from dataclasses import dataclass
from html import unescape
from typing import Any
from urllib.parse import urljoin

import requests
from bs4 import BeautifulSoup


HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (compatible; LocalJobSearchDashboard/0.1; "
        "+http://localhost; human-in-the-loop)"
    )
}


@dataclass
class ScrapeResult:
    source_url: str
    jobs: list[dict[str, Any]]
    error: str | None = None


def clean_text(value: str | None, limit: int = 5000) -> str:
    if not value:
        return ""
    text = BeautifulSoup(value, "html.parser").get_text(" ")
    text = unescape(text)
    text = re.sub(r"\s+", " ", text).strip()
    return text[:limit]


def _as_list(value: Any) -> list[Any]:
    if isinstance(value, list):
        return value
    return [value]


def _flatten_json_ld(payload: Any) -> list[dict[str, Any]]:
    nodes: list[dict[str, Any]] = []
    if isinstance(payload, list):
        for item in payload:
            nodes.extend(_flatten_json_ld(item))
    elif isinstance(payload, dict):
        nodes.append(payload)
        graph = payload.get("@graph")
        if graph:
            nodes.extend(_flatten_json_ld(graph))
    return nodes


def _is_job_posting(node: dict[str, Any]) -> bool:
    node_type = node.get("@type")
    if isinstance(node_type, list):
        return any(str(item).lower() == "jobposting" for item in node_type)
    return str(node_type).lower() == "jobposting"


def _location_text(job_location: Any) -> str:
    locations: list[str] = []
    for item in _as_list(job_location):
        if isinstance(item, str):
            locations.append(item)
            continue
        if not isinstance(item, dict):
            continue
        address = item.get("address", item)
        if isinstance(address, str):
            locations.append(address)
            continue
        if isinstance(address, dict):
            parts = [
                address.get("addressLocality"),
                address.get("addressRegion"),
                address.get("addressCountry"),
            ]
            location = ", ".join(str(part) for part in parts if part)
            if location:
                locations.append(location)
    return " / ".join(locations)


def _company_text(value: Any) -> str:
    if isinstance(value, dict):
        return str(value.get("name") or "")
    if isinstance(value, str):
        return value
    return ""


def _jobs_from_json_ld(soup: BeautifulSoup, source_url: str) -> list[dict[str, Any]]:
    jobs: list[dict[str, Any]] = []
    for script in soup.find_all("script", attrs={"type": "application/ld+json"}):
        raw = script.string or script.get_text()
        if not raw:
            continue
        try:
            payload = json.loads(raw)
        except json.JSONDecodeError:
            continue
        for node in _flatten_json_ld(payload):
            if not _is_job_posting(node):
                continue
            url = str(node.get("url") or source_url)
            jobs.append(
                {
                    "title": clean_text(str(node.get("title") or "Untitled role"), 180),
                    "company": clean_text(_company_text(node.get("hiringOrganization")), 160),
                    "location": clean_text(_location_text(node.get("jobLocation")), 180),
                    "url": urljoin(source_url, url),
                    "description": clean_text(str(node.get("description") or ""), 6000),
                }
            )
    return jobs


def _nearby_text(anchor: Any) -> str:
    container = anchor
    for _ in range(3):
        if container.parent is None:
            break
        container = container.parent
    return clean_text(container.get_text(" "), 1800)


def _jobs_from_links(soup: BeautifulSoup, source_url: str, source_name: str) -> list[dict[str, Any]]:
    jobs: list[dict[str, Any]] = []
    seen: set[str] = set()
    job_signal = re.compile(r"(job|career|position|opening|role|greenhouse|lever|workday)", re.I)

    for anchor in soup.find_all("a", href=True):
        title = clean_text(anchor.get_text(" "), 180)
        href = str(anchor.get("href") or "")
        absolute_url = urljoin(source_url, href)
        if absolute_url in seen:
            continue
        if len(title) < 5 or len(title) > 180:
            continue
        if not (job_signal.search(href) or job_signal.search(title)):
            continue

        seen.add(absolute_url)
        jobs.append(
            {
                "title": title,
                "company": source_name,
                "location": "",
                "url": absolute_url,
                "description": _nearby_text(anchor),
            }
        )
        if len(jobs) >= 50:
            break
    return jobs


def scrape_source(source_name: str, source_url: str) -> ScrapeResult:
    try:
        response = requests.get(source_url, headers=HEADERS, timeout=20)
        response.raise_for_status()
    except requests.RequestException as exc:
        return ScrapeResult(source_url=source_url, jobs=[], error=str(exc))

    soup = BeautifulSoup(response.text, "html.parser")
    jobs = _jobs_from_json_ld(soup, source_url)
    if not jobs:
        jobs = _jobs_from_links(soup, source_url, source_name)

    normalized: list[dict[str, Any]] = []
    seen: set[str] = set()
    for job in jobs:
        url = job.get("url")
        title = clean_text(str(job.get("title") or ""), 180)
        if not url or not title or url in seen:
            continue
        seen.add(url)
        normalized.append(
            {
                "title": title,
                "company": clean_text(str(job.get("company") or source_name), 160),
                "location": clean_text(str(job.get("location") or ""), 180),
                "url": str(url),
                "description": clean_text(str(job.get("description") or ""), 6000),
            }
        )
    return ScrapeResult(source_url=source_url, jobs=normalized)

