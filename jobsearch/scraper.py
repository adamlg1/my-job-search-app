from __future__ import annotations

import json
import re
from dataclasses import dataclass
from html import unescape
from typing import Any
from urllib.parse import urlencode, urljoin, urlparse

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


def _jobs_from_lever(soup: BeautifulSoup, source_url: str, source_name: str) -> list[dict[str, Any]]:
    jobs: list[dict[str, Any]] = []
    for posting in soup.select(".posting"):
        link = posting.select_one("a.posting-title[href]") or posting.find("a", href=True)
        if not link:
            continue
        title_node = posting.select_one('[data-qa="posting-name"]') or link
        title = clean_text(title_node.get_text(" "), 180)
        if not title or title.lower() == "apply":
            continue
        location = clean_text(
            " / ".join(node.get_text(" ") for node in posting.select(".location")),
            180,
        )
        description = clean_text(posting.get_text(" "), 1800)
        jobs.append(
            {
                "title": title,
                "company": source_name,
                "location": location,
                "url": urljoin(source_url, str(link.get("href") or "")),
                "description": description,
            }
        )
    return jobs


def _jobs_from_greenhouse(soup: BeautifulSoup, source_url: str, source_name: str) -> list[dict[str, Any]]:
    jobs: list[dict[str, Any]] = []
    for row in soup.select("tr.job-post"):
        link = row.find("a", href=True)
        if not link:
            continue
        title_node = link.select_one("p:not(.body__secondary)") or link
        location_node = link.select_one(".body__secondary, .body--metadata")
        title = clean_text(title_node.get_text(" "), 180)
        if not title:
            continue
        jobs.append(
            {
                "title": title,
                "company": source_name,
                "location": clean_text(location_node.get_text(" ") if location_node else "", 180),
                "url": urljoin(source_url, str(link.get("href") or "")),
                "description": clean_text(row.get_text(" "), 1800),
            }
        )
    return jobs


def _schooljobs_agency(source_url: str) -> str | None:
    parts = [part for part in urlparse(source_url).path.split("/") if part]
    if len(parts) >= 2 and parts[0].lower() == "careers":
        return parts[1]
    return None


def _jobs_from_schooljobs(session: requests.Session, source_url: str, source_name: str) -> ScrapeResult:
    parsed = urlparse(source_url)
    agency = _schooljobs_agency(source_url)
    if not agency:
        return ScrapeResult(source_url=source_url, jobs=[])

    params = {"agency": agency, "page": "1"}
    endpoint = f"{parsed.scheme}://{parsed.netloc}/careers/{agency}/home/loadJobsOnMaps?{urlencode(params)}"
    try:
        response = session.get(
            endpoint,
            headers={**HEADERS, "X-Requested-With": "XMLHttpRequest", "Referer": source_url},
            timeout=20,
        )
        response.raise_for_status()
        payload = response.json()
    except (requests.RequestException, ValueError) as exc:
        return ScrapeResult(source_url=source_url, jobs=[], error=str(exc))

    jobs: list[dict[str, Any]] = []
    for item in payload.get("jobList", [])[:80]:
        job_id = item.get("ID")
        slug = str(item.get("JobTitle") or "").strip("/")
        title = clean_text(str(item.get("Classification") or slug.replace("-", " ").title()), 180)
        if not job_id or not title:
            continue
        path = f"/careers/{agency}/jobs/{job_id}"
        if slug:
            path += f"/{slug}"
        details = [
            str(item.get("JobType") or ""),
            str(item.get("SalaryInfo") or ""),
            f"Category: {', '.join(item.get('Categories') or [])}" if item.get("Categories") else "",
            f"Department: {item.get('DepartmentName')}" if item.get("DepartmentName") else "",
            str(item.get("OpenDate") or ""),
            str(item.get("CloseDate") or ""),
            str(item.get("FullDescription") or ""),
        ]
        jobs.append(
            {
                "title": title,
                "company": source_name,
                "location": clean_text(str(item.get("Location") or ""), 180),
                "url": urljoin(source_url, path),
                "description": clean_text(" ".join(part for part in details if part), 6000),
            }
        )
    return ScrapeResult(source_url=source_url, jobs=jobs)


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
    job_url_signal = re.compile(r"(/job/|/jobs/|/jobposting/|jobid=|gh_jid=|requisition)", re.I)
    blocked_titles = {
        "account",
        "account settings",
        "all jobs",
        "apply",
        "applications",
        "accessibility statement",
        "biometric data notice",
        "cancel",
        "career development",
        "clear",
        "english",
        "email job alerts",
        "events",
        "faculty positions",
        "help & support",
        "inbox",
        "job alert",
        "job details",
        "job match",
        "job opportunities",
        "l3harris recruitment fraud awareness message",
        "next posting",
        "previous posting",
        "privacy policy",
        "print",
        "profile",
        "staff positions",
        "student positions",
        "support",
        "terms of use",
        "utah valley university careers",
        "view all jobs",
        "work-study positions",
        "www.governmentjobs.com",
        "www.schooljobs.com",
    }
    blocked_path_signal = re.compile(
        r"(/applications/|/inbox/?$|/profilesettings/?$|/accountsettings/?$|/login/?$|/signin/?$|"
        r"/privacypolicy/?$|/termsofuse/?$|/accessibilitystatement/?$|/helpandsupport/|"
        r"/jobinterestcards/|mailto:|javascript:)",
        re.I,
    )

    for anchor in soup.find_all("a", href=True):
        title = clean_text(anchor.get_text(" "), 180)
        href = str(anchor.get("href") or "")
        absolute_url = urljoin(source_url, href)
        parsed_path = urlparse(absolute_url).path.lower().rstrip("/")
        if absolute_url in seen:
            continue
        if len(title) < 5 or len(title) > 180:
            continue
        if title.lower() in blocked_titles:
            continue
        if blocked_path_signal.search(parsed_path):
            continue
        if not job_url_signal.search(absolute_url):
            continue
        if parsed_path.endswith(("/jobs", "/search-jobs", "/careers", "/career")):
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
    session = requests.Session()
    # Keep the local app from inheriting dead Codex/shell proxy settings.
    session.trust_env = False
    try:
        response = session.get(source_url, headers=HEADERS, timeout=20)
        response.raise_for_status()
    except requests.RequestException as exc:
        return ScrapeResult(source_url=source_url, jobs=[], error=str(exc))

    if urlparse(source_url).netloc.lower().endswith(("schooljobs.com", "governmentjobs.com")):
        schooljobs_result = _jobs_from_schooljobs(session, source_url, source_name)
        if schooljobs_result.jobs or schooljobs_result.error:
            return schooljobs_result

    soup = BeautifulSoup(response.text, "html.parser")
    jobs = _jobs_from_json_ld(soup, source_url)
    if not jobs and "jobs.lever.co" in urlparse(source_url).netloc:
        jobs = _jobs_from_lever(soup, source_url, source_name)
    if not jobs and "greenhouse.io" in urlparse(source_url).netloc:
        jobs = _jobs_from_greenhouse(soup, source_url, source_name)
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
