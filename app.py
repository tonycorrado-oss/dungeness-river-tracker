import datetime
import re
import statistics
import urllib.request
import xml.etree.ElementTree as ET
from zoneinfo import ZoneInfo
import streamlit as st

st.set_page_config(page_title="Dungeness Basin Tracker", page_icon="🌊", layout="centered")

PACIFIC_TZ = ZoneInfo("America/Los_Angeles")


@st.cache_data(ttl=86400, show_spinner=False)
def get_usgs_historical_medians(site_id: str, month: int, day: int) -> tuple[float, float, int]:
    """Calculates true long-term and 3-year daily mean medians for the exact month and day."""
    url = (
        f"https://waterservices.usgs.gov/nwis/dv/?format=rdb"
        f"&sites={site_id}&parameterCd=00060&statCd=00003&startDT=1923-01-01"
    )
    all_values: list[float] = []
    recent_3yr_values: list[float] = []
    cutoff_year = datetime.datetime.now(PACIFIC_TZ).year - 3

    try:
        req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
        with urllib.request.urlopen(req, timeout=15) as response:
            lines = response.read().decode("utf-8", errors="ignore").splitlines()

        for line in lines:
            if not line or line.startswith(("#", "agency_cd", "5s")):
                continue
            parts = line.split("\t")
            if len(parts) < 4:
                continue

            try:
                dt = datetime.date.fromisoformat(parts[2].strip())
                if dt.month == month and dt.day == day:
                    flow = float(parts[3].strip())
                    if flow >= 0:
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


@st.cache_data(ttl=300, show_spinner=False)
def query_usgs_live_cfs(site_id: str) -> float | None:
    """Fetches the latest instantaneous discharge (cfs) from the USGS WaterML API."""
    url = f"https://waterservices.usgs.gov/nwis/iv/?format=waterml,1.1&sites={site_id}&parameterCd=00060"
    try:
        req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
        with urllib.request.urlopen(req, timeout=10) as response:
            xml_data = response.read()

        root = ET.fromstring(xml_data)
        ns = {"ns": "http://www.cuahsi.org/waterML/1.1/"}
        for elem in reversed(root.findall(".//ns:value", ns)):
            if elem.text is not None:
                val = float(elem.text.strip())
                if val >= 0:
                    return round(val, 1)
    except Exception:
        return None
    return None


@st.cache_data(ttl=300, show_spinner=False)
def query_ecology_recent_cfs(station_id: str = "18A050", max_age_minutes: int = 120) -> tuple[float | None, str | None]:
    """
    Fetches WA Dept of Ecology Freshwater DataStream page/endpoints for Station 18A050
    and extracts the latest Discharge reading (ft^3/s) within max_age_minutes.
    """
    now = datetime.datetime.now(PACIFIC_TZ)
    urls = [
        f"https://apps.ecology.wa.gov/continuousflowandwq/StationDetails?sta={station_id}",
        f"https://apps.ecology.wa.gov/continuousflowandwq?station={station_id}",
    ]

    headers = {
        "User-Agent": "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36",
        "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
    }

    for url in urls:
        try:
            req = urllib.request.Request(url, headers=headers)
            with urllib.request.urlopen(req, timeout=12) as response:
                html = response.read().decode("utf-8", errors="ignore")

            clean_text = re.sub(r"<[^>]+>", " ", html)
            clean_text = re.sub(r"\s+", " ", clean_text)

            # Pattern 1: "Latest values as of MM/DD/YYYY HH:MM AM/PM ... Discharge = XXX.XX ft^3/s"
            ts_match = re.search(
                r"Latest values as of\s+(\d{1,2}/\d{1,2}/\d{4})\s+(\d{1,2}:\d{2}\s*(?:AM|PM))",
                clean_text,
                re.IGNORECASE,
            )
            dsg_match = re.search(
                r"Discharge\s*=?\s*([\d,]+\.?\d*)\s*(?:ft\^3/s|cfs)",
                clean_text,
                re.IGNORECASE,
            )

            if ts_match and dsg_match:
                dt_str = f"{ts_match.group(1)} {ts_match.group(2).upper()}"
                reading_dt = datetime.datetime.strptime(dt_str, "%m/%d/%Y %I:%M %p").replace(tzinfo=PACIFIC_TZ)
                age_minutes = (now - reading_dt).total_seconds() / 60.0

                if -5 <= age_minutes <= max_age_minutes:
                    flow_val = float(dsg_match.group(1).replace(",", ""))
                    if flow_val >= 0:
                        return round(flow_val, 1), reading_dt.strftime("%I:%M %p").lstrip("0")

            # Pattern 2: StationDetails parameter table row ("Discharge ... 1999-11-04 - YYYY-MM-DD ... XXX.XX ft^3/s")
            table_match = re.search(
                r"Discharge\s+\d{4}-\d{2}-\d{2}\s*-\s*(\d{4}-\d{2}-\d{2})\s+([\d,]+\.?\d*)\s*(?:ft\^3/s|cfs)",
                clean_text,
                re.IGNORECASE,
            )
            if table_match:
                rec_date = datetime.date.fromisoformat(table_match.group(1))
                if (now.date() - rec_date).days <= 1:
                    flow_val = float(table_match.group(2).replace(",", ""))
                    if flow_val >= 0:
                        return round(flow_val, 1), rec_date.strftime("%b %d")
        except Exception:
            continue

    return None, None


@st.fragment(run_every=600)
def render_dungeness_dashboard() -> None:
    now = datetime.datetime.now(PACIFIC_TZ)
    current_date_str = now.strftime("%B %d, %Y")
    month_day_str = now.strftime("%B %d")

    # 1. Historical medians for today's exact month & day
    bar1_val, bar2_val, record_years = get_usgs_historical_medians("12048000", now.month, now.day)

    # 2. Live USGS and recent WA Ecology reading (< 2 hours old)
    raw_usgs = query_usgs_live_cfs("12048000")
    raw_ecology, ecology_time_str = query_ecology_recent_cfs("18A050", max_age_minutes=120)

    bar3_val = raw_usgs if raw_usgs is not None else 0.0
    bar3_label = f"{bar3_val:g} cfs" if raw_usgs is not None else "Offline"

    bar4_val = raw_ecology if raw_ecology is not None else 0.0
    bar4_label = f"{bar4_val:g} cfs" if raw_ecology is not None else "No Reading (< 2h)"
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
        bar3_color = "#D4AF37"
    elif 62.5 <= bar3_val <= 120:
        bar3_color = "#CC7722"
        blink_class = "blink-ochre"
        animation_css = """
            @keyframes pulseOchre { 0%, 100% { opacity: 1.0; } 50% { opacity: 0.15; } }
            .blink-ochre { animation: pulseOchre 5s infinite steps(1, start); }
        """
    else:
        bar3_color = "#FF0000"
        text_color_override = "#FFFFFF"
        blink_class = "blink-red"
        animation_css = """
            @keyframes pulseRed { 0%, 100% { opacity: 1.0; } 50% { opacity: 0.15; } }
            .blink-red { animation: pulseRed 3s infinite steps(1, start); }
        """

    # 4. Proportional bar widths scaled relative to the largest numeric value
    max_val = max(bar1_val, bar2_val, bar3_val, bar4_val, 1.0)
    w1 = f"{min(90.0, (bar1_val / max_val) * 90.0):.2f}%"
    w2 = f"{min(90.0, (bar2_val / max_val) * 90.0):.2f}%"
    w3 = f"{min(90.0, (bar3_val / max_val) * 90.0):.2f}%"
    w4 = f"{min(90.0, (bar4_val / max_val) * 90.0):.2f}%"

    years_note = f"{record_years}-Year Record Pool" if record_years > 0 else "Historical Record Pool"

    st.markdown(
        f"""
        <style>
            .app-frame {{ background-color: #111111; font-family: sans-serif; padding: 20px; border-radius: 6px; color: #FFFFFF; width: 100%; }}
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

    if st.button("Refresh Readings Now"):
        st.cache_data.clear()
        st.rerun()


render_dungeness_dashboard()
