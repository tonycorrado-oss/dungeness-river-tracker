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
            for line in reversed(lines[-200:]):
                m = re.search(
                    r"(\d{1,2}/\d{1,2}/\d{4}|\d{4}-\d{2}-\d{2})\s+(\d{1,2}:\d{2})(?::\d{2})?\s+([\d]+\.?\d*)",
                    line,
                )
                if not m:
                    continue

                date_part, time_part, val_part = m.group(1), m.group(2), m.group(3)
                try:
                    flow_val = float(val_part)
                    if "/" in date_part:
                        dt_naive = datetime.datetime.strptime(f"{date_part} {time_part}", "%m/%d/%Y %H:%M")
                    else:
                        dt_naive = datetime.datetime.strptime(f"{date_part} {time_part}", "%Y-%m-%d %H:%M")

                    reading_dt = dt_naive.replace(tzinfo=pacific_zone)
                    age_minutes = (now - reading_dt).total_seconds() / 60.0

                    if -5 <= age_minutes <= max_age_minutes:
                        formatted_time = reading_dt.strftime("%I:%M %p").lstrip("0")
                        diag["note"] = f"Parsed {flow_val:g} cfs at {formatted_time} ({int(round(age_minutes))} min old)."
                        return round(flow_val, 1), formatted_time, diag
                except ValueError:
                    continue

        except urllib.error.HTTPError as e:
            diag["url"] = url
            diag["http_status"] = f"HTTP {e.code} ({e.reason})"
            diag["note"] = "Server returned an HTTP error."
        except Exception as e:
            diag["url"] = url
            diag["http_status"] = f"Connection Error ({type(e).__name__})"
            diag["note"] = str(e)

    return None, None, diag


@st.fragment(run_every=600)
def render_dungeness_dashboard():
    pacific_zone = ZoneInfo("America/Los_Angeles")
    now = datetime.datetime.now(pacific_zone)
    current_date_str = now.strftime("%B %d, %Y")
    month_day_str = now.strftime("%B %d")

    # 1. Calculate true historical medians for today's exact month & day
    bar1_val, bar2_val, record_years = get_usgs_historical_medians("12048000", now.month, now.day)

    # 2. Fetch live USGS and recent WA Ecology reading (within 2-hour window)
    raw_usgs = query_usgs_live_cfs("12048000")
    raw_ecology, ecology_time_str, ecology_diag = query_ecology_recent_cfs("18A050", max_age_minutes=120)

    bar3_val = raw_usgs if raw_usgs is not None else 0.0
    bar3_label = f"{bar3_val:g} cfs" if raw_usgs is not None else "Offline"

    bar4_val = raw_ecology if raw_ecology is not None else 0.0
    bar4_label = f"{bar4_val:g} cfs" if raw_ecology is not None else "No Reading (Last 2h)"
    ecology_sublabel = (
        f"Station 18A050 Schoolhouse Rd ({ecology_time_str})"
        if ecology_time_str
        else f"Station 18A050 Schoolhouse Rd ({current_date_str})"
    )

    # 3. Bar 3 threshold colors & pulse animations
    blink_class = ""
    animation_css = ""
    text_color_override = "#000000"

    if bar3_val > 120:
        bar3_color = "#D4AF37"  # Gold
    elif 62.5 <= bar3_val <= 120:
        bar3_color = "#CC7722"  # Deep Ochre
        blink_class = "blink-ochre"
        animation_css = """
            @keyframes pulseOchre { 0%, 100% { opacity: 1.0; } 50% { opacity: 0.15; } }
            .blink-ochre { animation: pulseOchre 5s infinite steps(1, start); }
        """
    else:
        bar3_color = "#FF0000"  # Red
        text_color_override = "#FFFFFF"
        blink_class = "blink-red"
        animation_css = """
            @keyframes pulseRed { 0%, 100% { opacity: 1.0; } 50% { opacity: 0.15; } }
            .blink-red { animation: pulseRed 3s infinite steps(1, start); }
        """

    # 4. Proportional bar lengths scaled against the largest numeric value
    max_val = max(bar1_val, bar2_val, bar3_val, bar4_val, 1.0)
    w1 = f"{(bar1_val / max_val) * 90:.2f}%"
    w2 = f"{(bar2_val / max_val) * 90:.2f}%"
    w3 = f"{(bar3_val / max_val) * 90:.2f}%"
    w4 = f"{(bar4_val / max_val) * 90:.2f}%"

    years_note = f"{record_years}-Year Record Pool" if record_years > 0 else "Historical Record Pool"

    st.markdown(
        f"""
        <style>
            .app-frame {{ background-color: #111111; font-family: sans-serif; padding: 20px; border-radius: 6px; color: #FFFFFF; width: 100%; margin-bottom: 14px; }}
            .app-header {{ font-size: 16px; font-weight: bold; margin-bottom: 25px; border-bottom: 1px solid #282828; padding-bottom: 12px; color: #E6E6E6; }}
            .bar-container {{ margin-bottom: 22px; display: flex; flex-wrap: wrap; align-items: center; }}
            .bar-heading {{ width: 100%; max-width: 260px; font-size: 13px; color: #B0B0B0; line-height: 1.4; margin-bottom: 5px; }}
            .track-slot {{ flex-grow: 1; background-color: #1A1A1A; height: 38px; border-radius: 3px; position: relative; display: flex; align-items: center; min-width: 200px; }}
            .fill-segment {{ height: 100%; border-radius: 3px; transition: width 0.4s ease; }}
            .data-readout {{ position: absolute; left: 15px; font-size: 13px; font-weight: bold; }}
            #b1-fill {{ width: {w1}; background-color: #808080; }}
            #b2-fill {{ width: {w2}; background-color: #1F77B4; }}
            #b3-fill {{ width: {w3}; background-color: {bar3_color}; }}
            #b4-fill {{ width: {w4}; background-color: #800080; }}
            {animation_css}
        </style>

        <div class="app-frame">
            <div class="app-header">Dungeness River Basin Operational Water Model</div>
            <div class="bar-container">
                <div class="bar-heading"><strong>Bar 1:</strong> Long-Term Historical Median<br><span style="color:#666666;">({years_note} for {month_day_str})</span></div>
                <div class="track-slot"><div id="b1-fill" class="fill-segment"></div><div class="data-readout" style="color: #FFFFFF; text-shadow: 1px 1px 2px rgba(0,0,0,0.9);">{bar1_val:g} cfs</div></div>
            </div>
            <div class="bar-container">
                <div class="bar-heading"><strong>Bar 2:</strong> 3-Year Historical Median<br><span style="color:#666666;">Median for {month_day_str} (Past 3 Years)</span></div>
                <div class="track-slot"><div id="b2-fill" class="fill-segment"></div><div class="data-readout" style="color: #FFFFFF; text-shadow: 1px 1px 2px rgba(0,0,0,0.9);">{bar2_val:g} cfs</div></div>
            </div>
            <div class="bar-container">
                <div class="bar-heading"><strong>Bar 3:</strong> Current Live Flow (USGS)<br><span style="color:#666666;">Gauge 12048000 Near Sequim ({current_date_str})</span></div>
                <div class="track-slot"><div id="b3-fill" class="fill-segment {blink_class}"></div><div class="data-readout" style="color: {text_color_override}; text-shadow: 1px 1px 1px rgba(255,255,255,0.1);">{bar3_label}</div></div>
            </div>
            <div class="bar-container">
                <div class="bar-heading"><strong>Bar 4:</strong> Ecology Mouth Gauge<br><span style="color:#666666;">{ecology_sublabel}</span></div>
                <div class="track-slot"><div id="b4-fill" class="fill-segment"></div><div class="data-readout" style="color: #FFFFFF; text-shadow: 1px 1px 2px rgba(0,0,0,0.9);">{bar4_label}</div></div>
            </div>
        </div>
        """,
        unsafe_allow_html=True,
    )

    # Collapsible diagnostic panel below the bars
    with st.expander("Telemetry Feed Diagnostics — WA Ecology Station 18A050", expanded=False):
        st.markdown(
            f"- **Checked At:** `{ecology_diag['checked_at']}`\n"
            f"- **HTTP Status:** `{ecology_diag['http_status']}`\n"
            f"- **Endpoint:** `{ecology_diag['url']}`\n"
            f"- **Parser Note:** {ecology_diag['note']}"
        )
        raw_preview = "\n".join(ecology_diag["last_lines"]) if ecology_diag["last_lines"] else "No lines returned."
        st.code(raw_preview, language="text")


render_dungeness_dashboard()
