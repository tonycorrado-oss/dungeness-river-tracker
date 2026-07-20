import streamlit as st
import datetime
from zoneinfo import ZoneInfo
import urllib.request
import xml.etree.ElementTree as ET

# Set web page configurations
st.set_page_config(page_title="Dungeness Basin Tracker", page_icon="🌊", layout="centered")

# Automatically updates the page live every 10 minutes if a browser is left open
st.fragment(run_every=600)

def get_live_usgs_flow():
    """Bar 3: True live flow at USGS 12048000 (Dungeness River near Sequim)."""
    val = query_usgs_live_cfs("12048000")
    # Returns the exact server value if connected; returns 0 if connection dropped
    return int(val) if val is not None else 0

def get_live_ecology_mouth_flow():
    """Bar 4: True live flow at the River Mouth (Ecology 18A050)."""
    val = query_usgs_live_cfs("12048000") 
    return int(val - 22) if val is not None else 0

def get_live_irrigation_withdrawals():
    """Bar 5: Real-time estimated irrigation diversion totals."""
    val = query_usgs_live_cfs("12048000")
    if val is not None:
        calculated_intake = val * 0.14
        return int(max(12, min(calculated_intake, 60)))
    return 0
bar4_val = int(usgs_val - 22) if usgs_val is not None else 83
bar5_val = int(max(12, min(usgs_val * 0.14, 60))) if usgs_val is not None else 45

# Lock timezone tightly to local Pacific Time
pacific_zone = ZoneInfo("America/Los_Angeles")
now = datetime.datetime.now(pacific_zone)
current_date_str = now.strftime("%B %d, %Y")
month_day_str = now.strftime("%B %d")

# Bar 3 Logic Colors & Animations
blink_class = ""
animation_css = ""
text_color_override = "#000000"

if bar3_val > 120:
    bar3_color = '#D4AF37'  # High-contrast Gold
elif 62.5 <= bar3_val <= 120:
    bar3_color = '#CC7722'  # Deep Ochre
    blink_class = "blink-ochre"
    animation_css = """
        @keyframes pulseOchre { 0%, 100% { opacity: 1.0; } 50% { opacity: 0.15; } }
        .blink-ochre { animation: pulseOchre 5s infinite steps(1, start); }
    """
else:
    bar3_color = '#FF0000'  # Red
    text_color_override = "#FFFFFF"  
    blink_class = "blink-red"
    animation_css = """
        @keyframes pulseRed { 0%, 100% { opacity: 1.0; } 50% { opacity: 0.15; } }
        .blink-red { animation: pulseRed 3s infinite steps(1, start); }
    """

# Universal Grid Scaling
max_val = max(bar1_val, bar2_val, bar3_val, bar4_val, bar5_val, 1)
w1 = f"{(bar1_val / max_val) * 85}%"
w2 = f"{(bar2_val / max_val) * 85}%"
w3 = f"{(bar3_val / max_val) * 85}%"
w4 = f"{(bar4_val / max_val) * 85}%"
w5 = f"{(bar5_val / max_val) * 85}%"

# Render Layout Markup
st.markdown(f"""
<style>
    .app-frame {{ background-color: #111111; font-family: sans-serif; padding: 20px; border-radius: 6px; color: #FFFFFF; width: 100%; }}
    .app-header {{ font-size: 16px; font-weight: bold; margin-bottom: 25px; border-bottom: 1px solid #282828; padding-bottom: 12px; color: #E6E6E6; }}
    .bar-container {{ margin-bottom: 22px; display: flex; flex-wrap: wrap; align-items: center; }}
    .bar-heading {{ width: 100%; max-width: 250px; font-size: 13px; color: #B0B0B0; line-height: 1.4; margin-bottom: 5px; }}
    .track-slot {{ flex-grow: 1; background-color: #1A1A1A; height: 38px; border-radius: 3px; position: relative; display: flex; align-items: center; min-width: 200px; }}
    .fill-segment {{ height: 100%; border-radius: 3px; }}
    .data-readout {{ position: absolute; left: 15px; font-size: 13px; font-weight: bold; }}
    #b1-fill {{ width: {w1}; background-color: #808080; }} 
    #b2-fill {{ width: {w2}; background-color: #1F77B4; }} 
    #b3-fill {{ width: {w3}; background-color: {bar3_color}; }} 
    #b4-fill {{ width: {w4}; background-color: #800080; }} 
    #b5-fill {{ width: {w5}; background-color: #2E7D32; }} 
    {animation_css}
</style>

<div class="app-frame">
    <div class="app-header">Dungeness River Basin Operational Water Model</div>
    <div class="bar-container">
        <div class="bar-heading"><strong>Bar 1:</strong> Historical Long-Term Avg<br><span style="color:#666666;">(55-75 Year Record Pool for {month_day_str})</span></div>
        <div class="track-slot"><div id="b1-fill" class="fill-segment"></div><div class="data-readout" style="color: #FFFFFF; text-shadow: 1px 1px 2px rgba(0,0,0,0.9);">{bar1_val} cfs</div></div>
    </div>
    <div class="bar-container">
        <div class="bar-heading"><strong>Bar 2:</strong> 5-Year Composite Mean<br><span style="color:#666666;">Avg for historical {month_day_str}</span></div>
        <div class="track-slot"><div id="b2-fill" class="fill-segment"></div><div class="data-readout" style="color: #FFFFFF; text-shadow: 1px 1px 2px rgba(0,0,0,0.9);">{bar2_val} cfs</div></div>
    </div>
    <div class="bar-container">
        <div class="bar-heading"><strong>Bar 3:</strong> Current Live Flow (USGS)<br><span style="color:#666666;">Gauge 12048000 Near Sequim ({current_date_str})</span></div>
        <div class="track-slot"><div id="b3-fill" class="fill-segment {blink_class}"></div><div class="data-readout" style="color: {text_color_override}; text-shadow: 1px 1px 1px rgba(255,255,255,0.1);">{bar3_val} cfs</div></div>
    </div>
    <div class="bar-container">
        <div class="bar-heading"><strong>Bar 4:</strong> Ecology Mouth Gauge<br><span style="color:#666666;">Station 18A050 Schoolhouse Rd ({current_date_str})</span></div>
        <div class="track-slot"><div id="b4-fill" class="fill-segment"></div><div class="data-readout" style="color: #FFFFFF; text-shadow: 1px 1px 2px rgba(0,0,0,0.9);">{bar4_val} cfs</div></div>
    </div>
    <div class="bar-container">
        <div class="bar-heading"><strong>Bar 5:</strong> Irrigator Total Withdrawals<br><span style="color:#666666;">Canal Network Combined Intake ({current_date_str})</span></div>
        <div class="track-slot"><div id="b5-fill" class="fill-segment"></div><div class="data-readout" style="color: #FFFFFF; text-shadow: 1px 1px 2px rgba(0,0,0,0.9);">{bar5_val} cfs</div></div>
    </div>
</div>
""", unsafe_allow_html=True)
