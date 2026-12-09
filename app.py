import datetime
import json
import re
import statistics
import urllib.request
import xml.etree.ElementTree as ET
from zoneinfo import ZoneInfo
import streamlit as st

st.set_page_config(page_title="Dungeness Basin Tracker", page_icon="🌊", layout="centered")

PACIFIC_TZ = ZoneInfo("America/Los_Angeles")


def get_water_year(dt: datetime.datetime) -> int:
    """USGS/Ecology water year begins October 1."""
    return dt.year + 1 if dt.month >= 10 else dt.year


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
def query_usgs_live_cfs(site_id: str) -> tuple[float | None, datetime.datetime | None]:
    """Fetches the latest instantaneous discharge (cfs) and Pacific datetime from USGS WaterML API."""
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
                    ts_attr = elem.attrib.get("dateTime")
                    dt_parsed = (
                        datetime.datetime.fromisoformat(ts_attr).astimezone(PACIFIC_TZ)
                        if ts_attr
                        else datetime.datetime.now(PACIFIC_TZ)
                    )
                    return round(val, 1), dt_parsed
    except Exception:
        return None, None
    return None, None


@st.cache_data(ttl=300, show_spinner=False)
def query_ecology_live_cfs(
    station_id: str = "18A050",
    enquiry_dt: datetime.datetime | None = None,
) -> tuple[float | None, datetime.datetime | None]:
    """
    Fetches current discharge (cfs) for WA Ecology Station 18A050 using:
      1) Ecology Freshwater DataStream POST chart API (GetChartData),
      2) Ecology StationData/Prod continuous discharge files (18A050_{WY}_DSG_FM.txt & 18A050_DSG_FM.txt),
      3) Freshwater DataStream StationDetails HTML page.
    Accepts readings from today's enquiry date (or within the last 6 hours across midnight).
    """
    now = enquiry_dt or datetime.datetime.now(PACIFIC_TZ)
    target_date = now.date()
    wy = get_water_year(now)
    start_str = (target_date - datetime.timedelta(days=1)).isoformat()
    end_str = (target_date + datetime.timedelta(days=1)).isoformat()

    base_headers = {
        "User-Agent": "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36",
        "Referer": f"https://apps.ecology.wa.gov/continuousflowandwq/StationDetails?sta={station_id}",
        "Origin": "https://apps.ecology.wa.gov",
    }

    def is_current_reading(dt_candidate: datetime.datetime) -> bool:
        age_hours = (now - dt_candidate).total_seconds() / 3600.0
        if age_hours < -0.25:
            return False
        # Valid if recorded on today's enquiry date OR within the last 6 hours (for early morning bursts)
        return dt_candidate.date() == target_date or age_hours <= 6.0

    # --- Source 1: Freshwater DataStream POST Chart Data API ---
    post_url = "https://apps.ecology.wa.gov/continuousflowandwq/StationDetails/GetChartData"
    post_payloads = [
        {"stationCode": station_id, "parameter": "Discharge", "startDate": start_str, "endDate": end_str},
        {"station": station_id, "parameterName": "Discharge", "startDate": start_str, "endDate": end_str},
    ]
    for payload_dict in post_payloads:
        try:
            data_bytes = json.dumps(payload_dict).encode("utf-8")
            headers = {**base_headers, "Content-Type": "application/json", "Accept": "application/json, */*"}
            req = urllib.request.Request(post_url, data=data_bytes, headers=headers, method="POST")
            with urllib.request.urlopen(req, timeout=12) as response:
                body = response.read().decode("utf-8", errors="ignore").strip()

            if body.startswith(("{", "[")):
                parsed = json.loads(body)
                series_list = parsed if isinstance(parsed, list) else parsed.get("series") or parsed.get("data") or []
                for entry in reversed(series_list):
                    # Handle Highcharts [timestamp_ms, value] pairs
                    if isinstance(entry, (list, tuple)) and len(entry) >= 2 and entry[1] is not None:
                        ts_val, flow_raw = entry[0], entry[1]
                        flow_val = float(flow_raw)
                        if flow_val >= 0 and isinstance(ts_val, (int, float)) and ts_val > 1e11:
                            dt_obj = datetime.datetime.fromtimestamp(ts_val / 1000.0, tz=PACIFIC_TZ)
                            if is_current_reading(dt_obj):
                                return round(flow_val, 1), dt_obj
                    # Handle dict objects {"x": ..., "y": ...} or {"dateTime": ..., "value": ...}
                    elif isinstance(entry, dict):
                        if "data" in entry and isinstance(entry["data"], list):
                            for pt in reversed(entry["data"]):
                                if isinstance(pt, (list, tuple)) and len(pt) >= 2 and pt[1] is not None:
                                    flow_val = float(pt[1])
                                    if flow_val >= 0 and isinstance(pt[0], (int, float)) and pt[0] > 1e11:
                                        dt_obj = datetime.datetime.fromtimestamp(pt[0] / 1000.0, tz=PACIFIC_TZ)
                                        if is_current_reading(dt_obj):
                                            return round(flow_val, 1), dt_obj
                        val = entry.get("y") if entry.get("y") is not None else entry.get("value", entry.get("Value"))
                        ts = entry.get("x") or entry.get("dateTime") or entry.get("DateTime")
                        if val is not None and ts is not None:
                            flow_val = float(val)
                            if flow_val >= 0:
                                dt_obj = None
                                if isinstance(ts, (int, float)) and ts > 1e11:
                                    dt_obj = datetime.datetime.fromtimestamp(ts / 1000.0, tz=PACIFIC_TZ)
                                elif isinstance(ts, str):
                                    try:
                                        dt_obj = datetime.datetime.fromisoformat(ts.replace("Z", "+00:00")).astimezone(PACIFIC_TZ)
                                    except ValueError:
                                        pass
                                if dt_obj and is_current_reading(dt_obj):
                                    return round(flow_val, 1), dt_obj
        except Exception:
            continue

    # --- Source 2: Ecology ContinuousFlowAndWQ Water-Year & Rolling Provisional Text Files ---
    txt_urls = [
        f"https://apps.ecology.wa.gov/ContinuousFlowAndWQ/StationData/Prod/{station_id}/{station_id}_{wy}_DSG_FM.txt",
        f"https://apps.ecology.wa.gov/ContinuousFlowAndWQ/StationData/Prod/{station_id}/{station_id}_DSG_FM.txt",
        f"https://apps.ecology.wa.gov/ContinuousFlowAndWQ/StationData/Prod/{station_id}/{station_id}_{wy}_DSG_DV.txt",
    ]

    for url in txt_urls:
        try:
            req = urllib.request.Request(url, headers={**base_headers, "Accept": "text/plain, */*"})
            with urllib.request.urlopen(req, timeout=12) as response:
                lines = [ln.strip() for ln in response.read().decode("utf-8", errors="ignore").splitlines() if ln.strip()]

            if not lines:
                continue

            # Locate the Discharge column index dynamically from header lines
            dsg_col_idx = None
            for hdr_line in lines[:60]:
                if re.search(r"\bdate\b", hdr_line, re.IGNORECASE) and re.search(
                    r"\b(discharge|flow|dsg|cfs)\b", hdr_line, re.IGNORECASE
                ):
                    cols = re.split(r"\t+|\s{2,}", hdr_line.strip())
                    for idx, col_name in enumerate(cols):
                        if re.search(r"(discharge|flow|dsg|cfs)", col_name, re.IGNORECASE):
                            dsg_col_idx = idx
                            break
                    if dsg_col_idx is not None:
                        break

            for line in reversed(lines):
                if line.startswith(("#", "Date", "DATE", "Station", "Parameter", "---")):
                    continue

                ts_match = re.match(
                    r"^(\d{1,2}/\d{1,2}/\d{4}|\d{4}-\d{2}-\d{2})(?:\s+(\d{1,2}:\d{2})(?::\d{2})?\s*(AM|PM)?)?",
                    line,
                    re.IGNORECASE,
                )
                if not ts_match:
                    continue

                date_part, time_part, ampm_part = ts_match.group(1), ts_match.group(2), ts_match.group(3)
                if time_part:
                    if ampm_part:
                        fmt = "%m/%d/%Y %I:%M %p" if "/" in date_part else "%Y-%m-%d %I:%M %p"
                        dt_naive = datetime.datetime.strptime(f"{date_part} {time_part} {ampm_part.upper()}", fmt)
                    else:
                        fmt = "%m/%d/%Y %H:%M" if "/" in date_part else "%Y-%m-%d %H:%M"
                        dt_naive = datetime.datetime.strptime(f"{date_part} {time_part}", fmt)
                else:
                    fmt = "%m/%d/%Y" if "/" in date_part else "%Y-%m-%d"
                    dt_naive = datetime.datetime.strptime(date_part, fmt).replace(hour=12, minute=0)

                dt_candidate = dt_naive.replace(tzinfo=PACIFIC_TZ)
                if not is_current_reading(dt_candidate):
                    continue

                cols = re.split(r"\t+|\s{2,}", line)
                flow_val = None
                if dsg_col_idx is not None and dsg_col_idx < len(cols):
                    m_num = re.search(r"^(\d+(?:\.\d+)?)$", cols[dsg_col_idx].strip())
                    if m_num:
                        flow_val = float(m_num.group(1))

                if flow_val is None:
                    remainder = line[ts_match.end():].strip()
                    for tok in re.split(r"[\t\s,]+", remainder):
                        if re.match(r"^\d+(?:\.\d+)?$", tok):
                            flow_val = float(tok)
                            break

                if flow_val is not None and flow_val >= 0:
                    return round(flow_val, 1), dt_candidate
        except Exception:
            continue

    # --- Source 3: Freshwater DataStream StationDetails HTML Page ---
    try:
        details_url = f"https://apps.ecology.wa.gov/continuousflowandwq/StationDetails?sta={station_id}"
        req = urllib.request.Request(details_url, headers={**base_headers, "Accept": "text/html, */*"})
        with urllib.request.urlopen(req, timeout=12) as response:
            html = response.read().decode("utf-8", errors="ignore")

        clean_text = re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", html))
        ts_match = re.search(
            r"Latest values as of\s+(\d{1,2}/\d{1,2}/\d{4}\s+\d{1,2}:\d{2}\s*(?:AM|PM))",
            clean_text,
            re.IGNORECASE,
        )
        dsg_match = re.search(
            r"Discharge\s*=?\s*([\d,]+\.?\d*)\s*(?:ft\^3/s|cfs)",
            clean_text,
            re.IGNORECASE,
        )
        if ts_match and dsg_match:
            dt_candidate = datetime.datetime.strptime(
                ts_match.group(1).upper(), "%m/%d/%Y %I:%M %p"
            ).replace(tzinfo=PACIFIC_TZ)
            flow_val = float(dsg_match.group(1).replace(",", ""))
            if flow_val >= 0 and is_current_reading(dt_candidate):
                return round(flow_val, 1), dt_candidate
    except Exception:
        pass

    return None, None


@st.cache_data(ttl=1800, show_spinner=False)
def query_dungeness_snotel(enquiry_date: datetime.date) -> tuple[float | None, float | None, str]:
    """
    Fetches Dungeness SNOTEL (Station 943:WA:SNTL) Snow Water Equivalent (WTEQ, inches)
    and Snow Depth (SNWD, inches) anchored to enquiry_date via NRCS AWDB Report Generator.
    """
    start_str = (enquiry_date - datetime.timedelta(days=1)).isoformat()
    end_str = enquiry_date.isoformat()
    url = (
        f"https://wcc.sc.egov.usda.gov/reportGenerator/view_csv/customSingleStationReport/daily/"
        f"943:WA:SNTL%7Cid=%22%22%7Cname/{start_str},{end_str}/WTEQ::value,SNWD::value"
    )
    enquiry_date_label = enquiry_date.strftime("%B %d, %Y")
    try:
        req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
        with urllib.request.urlopen(req, timeout=12) as response:
            lines = response.read().decode("utf-8", errors="ignore").splitlines()

        latest_swe = None
        latest_depth = None
        matched_date_label = enquiry_date_label

        for line in lines:
            if not line or line.startswith("#") or line.startswith("Date"):
                continue
            parts = [p.strip() for p in line.split(",")]
            if len(parts) >= 2 and parts[1]:
                try:
                    dt_row = datetime.date.fromisoformat(parts[0])
                    swe_val = float(parts[1])
                    depth_val = float(parts[2]) if len(parts) >= 3 and parts[2] else None
                    latest_swe = round(swe_val, 1)
                    latest_depth = round(depth_val, 1) if depth_val is not None else None
                    matched_date_label = dt_row.strftime("%B %d, %Y")
                except ValueError:
                    continue

        return latest_swe, latest_depth, matched_date_label
    except Exception:
        return None, None, enquiry_date_label


@st.fragment(run_every=600)
def render_dungeness_dashboard() -> None:
    now = datetime.datetime.now(PACIFIC_TZ)
    enquiry_date = now.date()
    enquiry_date_str = now.strftime("%B %d, %Y")
    month_day_str = now.strftime("%B %d")

    # 1. Historical medians for today's exact month & day
    bar1_val, bar2_val, record_years = get_usgs_historical_medians("12048000", now.month, now.day)

    # 2. Fetch live USGS 12048000 and current Ecology 18A050
    raw_usgs, usgs_dt = query_usgs_live_cfs("12048000")
    raw_ecology, ecology_dt = query_ecology_live_cfs("18A050", enquiry_dt=now)

    # Retain session_state Ecology reading only if it is from today's enquiry_date or < 6h old
    if "last_ecology_dt" in st.session_state:
        saved_dt = st.session_state["last_ecology_dt"]
        if not isinstance(saved_dt, datetime.datetime) or (
            saved_dt.date() != enquiry_date and (now - saved_dt).total_seconds() > 6 * 3600
        ):
            st.session_state.pop("last_ecology_val", None)
            st.session_state.pop("last_ecology_dt", None)

    if raw_ecology is not None and ecology_dt is not None:
        st.session_state["last_ecology_val"] = raw_ecology
        st.session_state["last_ecology_dt"] = ecology_dt
    elif "last_ecology_val" in st.session_state:
        raw_ecology = st.session_state["last_ecology_val"]
        ecology_dt = st.session_state.get("last_ecology_dt")

    bar3_val = raw_usgs if raw_usgs is not None else 0.0
    bar3_label = f"{bar3_val:g} cfs" if raw_usgs is not None else "Offline"
    usgs_time_str = usgs_dt.strftime("%b %d, %I:%M %p").replace(" 0", " ") if usgs_dt else enquiry_date_str
    usgs_sublabel = f"Gauge 12048000 Near Sequim ({usgs_time_str})"

    bar4_val = raw_ecology if raw_ecology is not None else 0.0
    bar4_label = f"{bar4_val:g} cfs" if raw_ecology is not None else f"Awaiting Ecology Burst ({month_day_str})"
    ecology_time_str = (
        ecology_dt.strftime("%b %d, %I:%M %p").replace(" 0", " ")
        if ecology_dt is not None
        else enquiry_date_str
    )
    ecology_sublabel = f"Station 18A050 Schoolhouse Rd ({ecology_time_str})"

    # 3. Streamflow Difference Box anchored strictly to today's enquiry date
    if raw_ecology is not None and raw_usgs is not None:
        diff_cfs = round(raw_ecology - raw_usgs, 1)
        sign_prefix = "+" if diff_cfs > 0 else ""
        reach_note = (
            "Net reach loss (diversions/infiltration exceeding tributary inflow)"
            if diff_cfs < 0
            else "Net reach gain between Sequim and River Mouth"
            if diff_cfs > 0
            else "Zero net difference between gauges"
        )
        diff_headline = f"{sign_prefix}{diff_cfs:g} cfs"
        diff_detail = (
            f"Ecology Mouth ({raw_ecology:g} cfs) − USGS Sequim ({raw_usgs:g} cfs) "
            f"• Enquiry Date: {enquiry_date_str} • {reach_note}"
        )
    else:
        diff_headline = f"Awaiting Ecology 18A050 Reading ({enquiry_date_str})"
        usgs_part = f"USGS Sequim: {raw_usgs:g} cfs" if raw_usgs is not None else "USGS Sequim: Offline"
        diff_detail = f"{usgs_part} • Enquiry Date: {enquiry_date_str}"

    # 4. Silver Dungeness SNOTEL Box anchored strictly to today's enquiry date
    swe_in, depth_in, snotel_date_str = query_dungeness_snotel(enquiry_date)
    if swe_in is not None:
        snotel_headline = f"{swe_in:g} in SWE"
        depth_part = f" • Snow Depth: {depth_in:g} in" if depth_in is not None else ""
        snotel_detail = (
            f"Dungeness SNOTEL Station 943 (Elev. 4,010 ft) • Enquiry Date: {enquiry_date_str} "
            f"(Reported: {snotel_date_str}){depth_part}"
        )
    else:
        snotel_headline = f"SNOTEL Reading Pending ({enquiry_date_str})"
        snotel_detail = f"Dungeness SNOTEL Station 943 (Elev. 4,010 ft) • Enquiry Date: {enquiry_date_str}"

    # 5. Bar 3 threshold colors & pulse animations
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

    # 6. Proportional bar widths scaled relative to the highest numeric value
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
            .diff-box {{
                background: linear-gradient(135deg, #1B4D3E 0%, #246A54 100%);
                border: 1px solid #4CAF50;
                border-left: 5px solid #66BB6A;
                border-radius: 5px;
                padding: 14px 18px;
                margin-top: 10px;
                margin-bottom: 14px;
                color: #FFFFFF;
            }}
            .diff-title {{ font-size: 12px; text-transform: uppercase; letter-spacing: 0.6px; color: #A5D6A7; font-weight: bold; margin-bottom: 4px; }}
            .diff-value {{ font-size: 20px; font-weight: bold; color: #FFFFFF; margin-bottom: 4px; }}
            .diff-sub {{ font-size: 12px; color: #E8F5E9; line-height: 1.4; }}
            .snotel-box {{
                background: linear-gradient(135deg, #D8DCE0 0%, #B8BEC4 100%);
                border: 1px solid #E5E8EB;
                border-left: 5px solid #7A828A;
                border-radius: 5px;
                padding: 14px 18px;
                color: #111111;
            }}
            .snotel-title {{ font-size: 12px; text-transform: uppercase; letter-spacing: 0.6px; color: #2C3136; font-weight: bold; margin-bottom: 4px; }}
            .snotel-value {{ font-size: 20px; font-weight: bold; color: #0A0C0E; margin-bottom: 4px; }}
            .snotel-sub {{ font-size: 12px; color: #22262A; line-height: 1.4; }}
            {animation_css}
        </style>

        <div class="app-frame">
            <div class="app-header">Dungeness River Basin Operational Water Model — {enquiry_date_str}</div>
            <div class="bar-container">
                <div class="bar-heading"><strong>Bar 1:</strong> Long-Term Historical Median<br><span style="color:#666666;">({years_note} for {month_day_str})</span></div>
                <div class="track-slot"><div id="b1-fill" class="fill-segment"></div><div class="data-readout" style="color: #FFFFFF; text-shadow: 1px 1px 2px rgba(0,0,0,0.9);">{bar1_val:g} cfs</div></div>
            </div>
            <div class="bar-container">
                <div class="bar-heading"><strong>Bar 2:</strong> 3-Year Historical Median<br><span style="color:#666666;">Median for {month_day_str} (Past 3 Years)</span></div>
                <div class="track-slot"><div id="b2-fill" class="fill-segment"></div><div class="data-readout" style="color: #FFFFFF; text-shadow: 1px 1px 2px rgba(0,0,0,0.9);">{bar2_val:g} cfs</div></div>
            </div>
            <div class="bar-container">
                <div class="bar-heading"><strong>Bar 3:</strong> Current Live Flow (USGS)<br><span style="color:#666666;">{usgs_sublabel}</span></div>
                <div class="track-slot"><div id="b3-fill" class="fill-segment {blink_class}"></div><div class="data-readout" style="color: {text_color_override}; text-shadow: 1px 1px 1px rgba(255,255,255,0.1);">{bar3_label}</div></div>
            </div>
            <div class="bar-container">
                <div class="bar-heading"><strong>Bar 4:</strong> Ecology Mouth Gauge<br><span style="color:#666666;">{ecology_sublabel}</span></div>
                <div class="track-slot"><div id="b4-fill" class="fill-segment"></div><div class="data-readout" style="color: #FFFFFF; text-shadow: 1px 1px 2px rgba(0,0,0,0.9);">{bar4_label}</div></div>
            </div>
            <div class="diff-box">
                <div class="diff-title">Streamflow Difference Between the Two Gauges (18A050 − 12048000)</div>
                <div class="diff-value">{diff_headline}</div>
                <div class="diff-sub">{diff_detail}</div>
            </div>
            <div class="snotel-box">
                <div class="snotel-title">Dungeness SNOTEL Snowpack ({enquiry_date_str})</div>
                <div class="snotel-value">{snotel_headline}</div>
                <div class="snotel-sub">{snotel_detail}</div>
            </div>
        </div>
        """,
        unsafe_allow_html=True,
    )

    if st.button("Refresh Readings Now"):
        st.cache_data.clear()
        st.session_state.pop("last_ecology_val", None)
        st.session_state.pop("last_ecology_dt", None)
        st.rerun()


render_dungeness_dashboard()
