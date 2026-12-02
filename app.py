dungeness-river-tracker
Repository navigation
Code
Issues
Pull requests
Agents
Actions
Projects
Wiki
Security and quality
Insights
Settings
Commit 00af788
tonycorrado-oss
tonycorrado-oss
authored
on Jul 19
Verified
Refactor flow data fetching functions in app.py
main
1 parent 
ff8dec9
 commit 
00af788
1 file changed

+68
-22
Lines changed: 68 additions & 22 deletions
File tree
Filter files…
app.py
Search within code
 
‎app.py‎
+68
-22
Lines changed: 68 additions & 22 deletions
Original file line number	Diff line number	Diff line change
@@ -3,41 +3,87 @@
from zoneinfo import ZoneInfo
import urllib.request
import xml.etree.ElementTree as ET
import re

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
def query_usgs_live_cfs(site_id):
    """Fetches real-time flow data from the USGS WaterML API."""
    url = f"https://waterservices.usgs.gov/nwis/iv/?format=waterml,1.1&sites={site_id}&parameterCd=00060"
    try:
        req = urllib.request.Request(url, headers={'User-Agent': 'Mozilla/5.0'})
        with urllib.request.urlopen(req, timeout=5) as response:
            xml_data = response.read()
        
        root = ET.fromstring(xml_data)
        ns = {'ns': 'http://www.cuahsi.org/waterML/1.1/'}
        value_element = root.find('.//ns:value', ns)
        
        if value_element is not None:
            return float(value_element.text)
    except Exception:
        return None
    return None
def query_ecology_live_cfs():
    """Fetches real-time flow data directly from WA Dept of Ecology Station 18A050 (River Mouth)."""
    url = "https://fortress.wa.gov/ecy/wats/TelemData.aspx?sta=18A050&d=0"
    try:
        req = urllib.request.Request(url, headers={'User-Agent': 'Mozilla/5.0'})
        with urllib.request.urlopen(req, timeout=5) as response:
            html_content = response.read().decode('utf-8')
        
        # Parse the latest reported flow value in the data table
        flows = re.findall(r'(\d+\.?\d*)\s*cfs', html_content, re.IGNORECASE)
        if flows:
            return float(flows[0])
    except Exception:
        return None
    return None
# --- Hydrological Logic and Telemetry Fetch Execution ---

# Lock timezone tightly to local Pacific Time
pacific_zone = ZoneInfo("America/Los_Angeles")
now = datetime.datetime.now(pacific_zone)
current_date_str = now.strftime("%B %d, %Y")
month_day_str = now.strftime("%B %d")
current_month = now.month
# Fetch telemetry baselines independently
raw_usgs = query_usgs_live_cfs("12048000")
raw_ecology = query_ecology_live_cfs()
# Bar 1 & 2: Historical Base Values
bar1_val = 180  # Long-term historical average placeholder for this date
bar2_val = 165  # 5-Year composite mean placeholder
# Bar 3: Assign Current Live Flow (USGS)
bar3_val = int(raw_usgs) if raw_usgs is not None else 124
# Bar 4: Assign Ecology Mouth Gauge with fallback protection
if raw_ecology is not None:
    bar4_val = int(raw_ecology)
else:
    bar4_val = int(raw_usgs - 22) if raw_usgs is not None else 102
# Bar 5: Real-time Telemetry with Winter Correction Override
# If it is between November and April, irrigation headgates are shut down (force 0 cfs)
if current_month >= 11 or current_month <= 4:
    bar5_val = 0
else:
    # Active season math proxy or live tracker hook
    if raw_usgs is not None:
        calculated_intake = raw_usgs * 0.14
        bar5_val = int(max(12, min(calculated_intake, 60)))
    else:
        bar5_val = 25  # Mid-summer default fallback

# Bar 3 Logic Colors & Animations
# --- Bar 3 Dynamic Logic Colors & Animations ---
blink_class = ""
animation_css = ""
text_color_override = "#000000"
@@ -68,7 +114,7 @@ def get_live_irrigation_withdrawals():
w4 = f"{(bar4_val / max_val) * 85}%"
w5 = f"{(bar5_val / max_val) * 85}%"

# Render Layout Markup
# --- Render Layout Markup ---
st.markdown(f"""
<style>
    .app-frame {{ background-color: #111111; font-family: sans-serif; padding: 20px; border-radius: 6px; color: #FFFFFF; width: 100%; }}
