import datetime
import re
import statistics
import urllib.error
import urllib.request
import xml.etree.ElementTree as ET
from zoneinfo import ZoneInfo
import streamlit as st

# Set web page configurations
st.set_page_config(page_title="Dungeness Basin Tracker", page_icon="🌊", layout="centered")


@st.cache_data(ttl=86400)
def get_usgs_historical_medians(site_id: str, month: int, day: int):
    """Fetches daily mean discharge history from USGS and calculates true medians for the exact month/day."""
    url = (
        f"https://waterservices.usgs.gov/nwis/dv/?format=rdb"
        f"&sites={site_id}&parameterCd=00060&statCd=00003&startDT=1923-01-01"
    )
    all_values = []
    recent_3yr_values = []
    cutoff_year = datetime.datetime.now(ZoneInfo("America/Los_Angeles")).year - 3

    try:
        req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
        with urllib.request.urlopen(req, timeout=15) as response:
            lines = response.read().decode("utf-8").splitlines()

        for line in lines:
            if not line or line.startswith("#") or line.startswith("agency_cd") or line.startswith("5s"):
                continue
            parts = line.split("\t")
            if len(parts) < 4:
                continue

            date_str = parts[2].strip()
            val_str = parts[3].strip()

            try:
                dt = datetime.date.fromisoformat(date_str)
                if dt.month == month and dt.day == day:
                    flow = float(val_str)
                    all_values.append(flow)
                    if dt.year >= cutoff_year:
                        recent_3yr_values.append(flow)
            except ValueError:
                continue

        long_term_median = round(statistics.median(all_values), 1) if all_values else 0.0
        three_yr_median = round(statistics.median(recent_3yr_values), 1) if recent_3yr_values else 0.0
        return long_term_median, three_yr_median, len(all_values)

    except Exception:
        return 0.0, 0.0, 0


def query_usgs_live_cfs(site_id: str):
    """Fetches the latest instantaneous flow (cfs) from the USGS WaterML API."""
    url = f"https://waterservices.usgs.gov/nwis/iv/?format=waterml,1.1&sites={site_id}&parameterCd=00060"
    try:
        req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
        with urllib.request.urlopen(req, timeout=8) as response:
            xml_data = response.read()

        root = ET.fromstring(xml_data)
        ns = {"ns": "http://www.cuahsi.org/waterML/1.1/"}
        values = root.findall(".//ns:value", ns)
        if values and values[-1].text is not None:
            return round(float(values[-1].text), 1)
    except Exception:
        return None
    return None


def query_ecology_recent_cfs(station_id: str = "18A050", max_age_minutes: int = 120):
    """
    Fetches WA Dept of Ecology 15-minute provisional discharge data for Station 18A050,
    returns the most recent reading within max_age_minutes (default 2 hours), and
    captures diagnostic metadata (HTTP status, checked timestamp, and last 3 raw lines).
    """
    pacific_zone = ZoneInfo("America/Los_Angeles")
    now = datetime.datetime.now(pacific_zone)
    checked_at_str = now.strftime("%Y-%m-%d %I:%M:%S %p %Z")

    candidate_urls = [
        f"https://apps.ecology.wa.gov/ContinuousFlowAndWQ/StationData/Prod/{station_id}/{station_id}_DSG_FM.txt",
        f"https://apps.ecology.wa.gov/ContinuousFlowAndWQ/StationData/Prod/{station_id}/{station_id}_DSG_PROV.txt",
    ]

    diag = {
        "checked_at": checked_at_str,
        "url": candidate_urls[0],
        "http_status": "No Response",
        "last_lines": [],
        "note": "No matching reading within 2-hour window.",
    }

    for url in candidate_urls:
        try:
            req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
            with urllib.request.urlopen(req, timeout=10) as response:
                status_code = response.getcode()
                raw_text = response.read().decode("utf-8", errors="ignore")

            lines = [ln.strip() for ln in raw_text.splitlines() if ln.strip()]
            diag["url"] = url
            diag["http_status"] = f"HTTP {status_code}"
            diag["last_lines"] = lines[-3:] if lines else ["(Empty response body)"]

            # Scan lines from bottom up to find the latest timestamped discharge value
            for line in reversed(lines[-200
