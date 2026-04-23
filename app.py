import sqlite3
import hashlib
import json
import re
from datetime import datetime
from typing import Optional
from urllib.request import urlopen
from urllib.error import URLError

import pandas as pd
import streamlit as st
import streamlit.components.v1 as components

st.set_page_config(page_title="Boston Parking App", layout="wide")

DB_PATH = "boston_parking_users.db"
ADMIN_USERNAME = "admin"
ADMIN_PASSWORD = "admin123"
SEAPORT_LAT = 42.3519
SEAPORT_LON = -71.0476


def hash_password(password: str) -> str:
    return hashlib.sha256(password.encode()).hexdigest()


def format_user_id(user_id: int) -> str:
    return str(user_id).zfill(10)


def is_valid_email(email: str) -> bool:
    pattern = r"^[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}$"
    return re.fullmatch(pattern, email.strip()) is not None


def clean_phone(phone: str) -> str:
    return re.sub(r"\D", "", phone)


def is_valid_phone(phone: str) -> bool:
    return len(clean_phone(phone)) == 10


def init_db() -> None:
    conn = sqlite3.connect(DB_PATH)
    cur = conn.cursor()

    cur.execute(
        """
        CREATE TABLE IF NOT EXISTS users (
            id INTEGER PRIMARY KEY,
            full_name TEXT NOT NULL,
            username TEXT NOT NULL UNIQUE,
            email TEXT NOT NULL,
            phone TEXT NOT NULL,
            password_hash TEXT NOT NULL,
            created_at TEXT NOT NULL
        )
        """
    )

    cur.execute(
        """
        CREATE TABLE IF NOT EXISTS search_logs (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            user_id TEXT,
            username TEXT,
            query_text TEXT NOT NULL,
            matched_street TEXT,
            searched_at TEXT NOT NULL
        )
        """
    )

    conn.commit()
    conn.close()


def create_user(full_name: str, username: str, email: str, phone: str, password: str):
    email = email.strip()
    cleaned_phone = clean_phone(phone)

    if not is_valid_email(email):
        return False, "Please enter a valid email address.", None

    if not is_valid_phone(phone):
        return False, "Please enter a valid 10-digit phone number.", None

    try:
        conn = sqlite3.connect(DB_PATH)
        cur = conn.cursor()
        cur.execute(
            """
            INSERT INTO users (full_name, username, email, phone, password_hash, created_at)
            VALUES (?, ?, ?, ?, ?, ?)
            """,
            (
                full_name.strip(),
                username.strip(),
                email,
                cleaned_phone,
                hash_password(password),
                datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
            ),
        )
        user_id = cur.lastrowid
        conn.commit()
        conn.close()
        return True, f"Account created successfully. Your user_id is {format_user_id(user_id)}.", user_id
    except sqlite3.IntegrityError:
        return False, "That username already exists. Please choose another one.", None
    except Exception as e:
        return False, f"Database error: {e}", None


def authenticate_user(username: str, password: str):
    conn = sqlite3.connect(DB_PATH)
    cur = conn.cursor()
    cur.execute(
        "SELECT id, full_name, username, email, phone, password_hash, created_at FROM users WHERE username = ?",
        (username.strip(),),
    )
    row = cur.fetchone()
    conn.close()

    if not row:
        return False, None

    if row[5] != hash_password(password):
        return False, None

    return True, {
        "user_id": format_user_id(row[0]),
        "full_name": row[1],
        "username": row[2],
        "email": row[3],
        "phone": row[4],
        "created_at": row[6],
    }


def get_all_users_df() -> pd.DataFrame:
    conn = sqlite3.connect(DB_PATH)
    df = pd.read_sql_query(
        "SELECT id, full_name, username, email, phone, created_at FROM users ORDER BY id DESC",
        conn,
    )
    conn.close()
    df["user_id"] = df["id"].apply(format_user_id)
    df = df[["user_id", "full_name", "username", "email", "phone", "created_at"]]
    return df


def log_search(user_id: str, username: str, query_text: str, matched_street: Optional[str]) -> None:
    conn = sqlite3.connect(DB_PATH)
    cur = conn.cursor()
    cur.execute(
        """
        INSERT INTO search_logs (user_id, username, query_text, matched_street, searched_at)
        VALUES (?, ?, ?, ?, ?)
        """,
        (
            user_id,
            username,
            query_text.strip(),
            matched_street,
            datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        ),
    )
    conn.commit()
    conn.close()


def get_top_searches_df(limit: int = 10) -> pd.DataFrame:
    conn = sqlite3.connect(DB_PATH)
    df = pd.read_sql_query(
        """
        SELECT
            COALESCE(matched_street, query_text) AS searched_item,
            COUNT(*) AS total_searches
        FROM search_logs
        GROUP BY COALESCE(matched_street, query_text)
        ORDER BY total_searches DESC, searched_item ASC
        LIMIT ?
        """,
        conn,
        params=(limit,),
    )
    conn.close()
    return df


def get_recent_search_logs_df(limit: int = 20) -> pd.DataFrame:
    conn = sqlite3.connect(DB_PATH)
    df = pd.read_sql_query(
        """
        SELECT user_id, username, query_text, matched_street, searched_at
        FROM search_logs
        ORDER BY id DESC
        LIMIT ?
        """,
        conn,
        params=(limit,),
    )
    conn.close()
    return df


def ensure_session_defaults() -> None:
    defaults = {
        "app_view": "landing",
        "current_user": None,
        "is_admin": False,
    }
    for key, value in defaults.items():
        if key not in st.session_state:
            st.session_state[key] = value


def logout() -> None:
    st.session_state.app_view = "landing"
    st.session_state.current_user = None
    st.session_state.is_admin = False


def get_simple_weather_label() -> str:
    weather_url = (
        "https://api.open-meteo.com/v1/forecast"
        f"?latitude={SEAPORT_LAT}&longitude={SEAPORT_LON}&current=weather_code"
    )
    try:
        with urlopen(weather_url, timeout=10) as response:
            data = json.loads(response.read().decode("utf-8"))
        code = data.get("current", {}).get("weather_code")
    except (URLError, TimeoutError, ValueError, KeyError):
        return "cloudy"

    if code in {0, 1}:
        return "clear"
    if code in {2, 3, 45, 48}:
        return "cloudy"
    if code in {71, 73, 75, 77, 85, 86}:
        return "snow"
    if code in {51, 53, 55, 56, 57, 61, 63, 65, 66, 67, 80, 81, 82, 95, 96, 99}:
        return "rain"
    return "cloudy"


def build_map_html(
    current_date_text: str,
    current_day_text: str,
    current_time_text: str,
    weather_label: str,
    user_id: str,
    username: str,
) -> str:
    return f'''
<!DOCTYPE html>
<html>
<head>
<meta charset="utf-8"/>
<meta name="viewport" content="width=device-width, initial-scale=1.0">

<link rel="stylesheet" href="https://unpkg.com/leaflet@1.9.4/dist/leaflet.css"/>
<script src="https://unpkg.com/leaflet@1.9.4/dist/leaflet.js"></script>

<style>
html, body {{
    margin: 0;
    padding: 0;
    height: 100%;
    font-family: 'Inter', Arial, sans-serif;
    color: #1f2937;
}}

body {{
    background: linear-gradient(135deg, #1e3a8a, #2563eb, #60a5fa);
    overflow: hidden;
}}

.container {{
    display: flex;
    height: 100vh;
    width: 100%;
}}

.map-wrap {{
    position: relative;
    width: 72%;
    height: 100vh;
}}

#map {{
    width: 100%;
    height: 100vh;
}}

.panel {{
    width: 28%;
    padding: 22px;
    background: rgba(255, 255, 255, 0.92);
    backdrop-filter: blur(8px);
    border-left: 1px solid rgba(255,255,255,0.3);
    box-sizing: border-box;
    height: 100vh;
    overflow-y: auto;
    overflow-x: hidden;
}}

.panel h2 {{
    font-size: 26px;
    font-weight: 700;
    margin-top: 0;
    margin-bottom: 18px;
    color: #1e3a8a;
}}

.panel .current-meta {{
    background: white;
    border-radius: 14px;
    padding: 14px;
    line-height: 1.6;
    box-shadow: 0 6px 16px rgba(0,0,0,0.08);
    margin-bottom: 12px;
}}

.panel .street-name {{
    font-size: 20px;
    font-weight: 700;
    margin-bottom: 12px;
    color: #111827;
}}

.panel .section-label {{
    font-size: 12px;
    text-transform: uppercase;
    letter-spacing: 0.06em;
    color: #374151;
    margin-top: 16px;
    margin-bottom: 6px;
    font-weight: 700;
}}

.panel .section-box {{
    background: white;
    border-radius: 14px;
    padding: 14px;
    line-height: 1.5;
    word-break: break-word;
    box-shadow: 0 6px 16px rgba(0,0,0,0.08);
    margin-bottom: 12px;
}}

.panel .legend-row {{
    display: flex;
    align-items: flex-start;
    margin-bottom: 10px;
    gap: 10px;
}}

.panel .swatch {{
    width: 16px;
    height: 16px;
    border-radius: 5px;
    flex: 0 0 16px;
    margin-top: 2px;
}}

.info-divider {{
    height: 1px;
    background: rgba(255,255,255,0.45);
    margin: 16px 0;
}}

.search-box {{
    position: absolute;
    top: 16px;
    left: 16px;
    z-index: 1000;
    background: rgba(255,255,255,0.95);
    padding: 12px;
    border-radius: 14px;
    box-shadow: 0 10px 25px rgba(0,0,0,0.2);
}}

.search-box input {{
    padding: 10px;
    font-size: 15px;
    width: 260px;
    border-radius: 8px;
    border: 1px solid #cbd5e1;
    outline: none;
    transition: 0.2s;
}}

.search-box input:focus {{
    border-color: #2563eb;
    box-shadow: 0 0 0 2px rgba(37,99,235,0.2);
}}

.search-box button {{
    padding: 10px 14px;
    font-size: 15px;
    border-radius: 8px;
    border: none;
    background: linear-gradient(135deg, #2563eb, #1d4ed8);
    color: white;
    font-weight: 600;
    cursor: pointer;
    transition: 0.2s;
    margin-left: 6px;
}}

.search-box button:hover {{
    transform: translateY(-1px);
    box-shadow: 0 4px 12px rgba(0,0,0,0.2);
}}

.search-status {{
    margin-top: 8px;
    font-size: 13px;
    color: #374151;
}}
</style>
</head>

<body>
<div class="container">
    <div class="map-wrap">
        <div id="map"></div>

        <div class="search-box">
            <input type="text" id="search" placeholder="Search address"/>
            <button onclick="searchStreet()">Search</button>
            <div class="search-status" id="searchStatus"></div>
        </div>
    </div>

    <div class="panel">
        <h2>Parking Information</h2>

        <div class="current-meta">
            <div><strong>Date:</strong> {current_date_text}</div>
            <div><strong>Day:</strong> {current_day_text}</div>
            <div><strong>Time:</strong> {current_time_text}</div>
            <div><strong>Weather:</strong> {weather_label}</div>
        </div>

        <div class="section-label">Map Key</div>
        <div class="section-box">
            <div class="legend-row">
                <div class="swatch" style="background:#16a34a;"></div>
                <div>Parking allowed or meter parking available</div>
            </div>
            <div class="legend-row">
                <div class="swatch" style="background:#dc2626;"></div>
                <div>No parking, valet, tow zone, or no stopping</div>
            </div>
        </div>

        <div class="info-divider"></div>

        <div id="infoBox">
            <div class="section-box">Search an address to see the pin, street parking rules, and zip code.</div>
        </div>
    </div>
</div>

<script>
var map = L.map('map').setView([42.3519, -71.0476], 15);

L.tileLayer('https://{{s}}.basemaps.cartocdn.com/light_all/{{z}}/{{x}}/{{y}}{{r}}.png', {{
    attribution: '&copy; OpenStreetMap contributors & Carto',
    subdomains: 'abcd'
}}).addTo(map);

var bounds = L.latLngBounds(
    [42.3445, -71.0585],
    [42.3585, -71.0340]
);

map.fitBounds(bounds);
map.setMaxBounds(bounds.pad(0.15));

var activeLayer = null;
var addressMarker = null;

var parkingData = {{
    "Seaport Boulevard": {{
        zipCode: "02210",
        meter: "8AM–8PM",
        restrictions: "Meter parking on some blocks. Certain curb sections may convert to no parking or loading restrictions depending on block.",
        streetCleaning: "1st and 3rd Thursday, 12AM–7AM (prototype).",
        valet: "No standard valet rule stored in prototype.",
        tow: "Tow risk only where posted restrictions apply.",
        segments: [
            {{ status: "green", note: "Meter parking available", fractionStart: 0.00, fractionEnd: 0.55 }},
            {{ status: "red", note: "Restricted curb / no parking zone", fractionStart: 0.55, fractionEnd: 1.00 }}
        ]
    }},
    "Congress Street": {{
        zipCode: "02210",
        meter: "8AM–6PM",
        restrictions: "Mixed conditions. Some curb space functions as loading or restricted space.",
        streetCleaning: "Tuesday, 12AM–7AM (prototype).",
        valet: "No stored valet zone in prototype.",
        tow: "Tow possible where posted no-parking rules apply.",
        segments: [
            {{ status: "green", note: "Meter parking available", fractionStart: 0.00, fractionEnd: 0.65 }},
            {{ status: "red", note: "Loading / restricted curb", fractionStart: 0.65, fractionEnd: 1.00 }}
        ]
    }},
    "Northern Avenue": {{
        zipCode: "02210",
        meter: "9AM–7PM",
        restrictions: "Some areas may be restricted because of active curb management.",
        streetCleaning: "Friday, 12AM–7AM (prototype).",
        valet: "Valet zones present on part of the street in this prototype.",
        tow: "Tow risk on restricted portions.",
        segments: [
            {{ status: "red", note: "Valet / no stopping zone", fractionStart: 0.00, fractionEnd: 0.45 }},
            {{ status: "green", note: "Parking allowed on this portion", fractionStart: 0.45, fractionEnd: 1.00 }}
        ]
    }},
    "Summer Street": {{
        zipCode: "02210",
        meter: "8AM–8PM",
        restrictions: "Transit and curb restrictions may limit parking on some sections.",
        streetCleaning: "Monday, 12AM–7AM (prototype).",
        valet: "No stored valet rule in prototype.",
        tow: "Tow enforced on prohibited sections.",
        segments: [
            {{ status: "green", note: "Meter parking available", fractionStart: 0.00, fractionEnd: 0.50 }},
            {{ status: "red", note: "Restricted / tow risk section", fractionStart: 0.50, fractionEnd: 1.00 }}
        ]
    }},
    "D Street": {{
        zipCode: "02210",
        meter: "8AM–6PM",
        restrictions: "Street cleaning and active curb rules may affect parking by block.",
        streetCleaning: "Wednesday, 12AM–7AM (prototype).",
        valet: "No stored valet rule in prototype.",
        tow: "Tow possible on restricted sections.",
        segments: [
            {{ status: "red", note: "No stopping / tow zone", fractionStart: 0.00, fractionEnd: 0.35 }},
            {{ status: "green", note: "Parking allowed on this portion", fractionStart: 0.35, fractionEnd: 1.00 }}
        ]
    }}
}};

function clearLayer() {{
    if (activeLayer) {{
        map.removeLayer(activeLayer);
        activeLayer = null;
    }}
}}

function clearMarker() {{
    if (addressMarker) {{
        map.removeLayer(addressMarker);
        addressMarker = null;
    }}
}}

function getColor(status) {{
    if (status === "green") return "#16a34a";
    return "#dc2626";
}}

function getStreetKey(street) {{
    if (!street) return null;
    return Object.keys(parkingData).find(
        key => key.toLowerCase() === street.toLowerCase()
    );
}}

function updatePanel(street, addressLabel) {{
    var matchedKey = getStreetKey(street);
    var data = matchedKey ? parkingData[matchedKey] : null;

    if (!data) {{
        document.getElementById("infoBox").innerHTML =
            '<div class="street-name">' + (street || "Address not matched") + '</div>' +
            '<div class="section-label">Address</div>' +
            '<div class="section-box">' + (addressLabel || "No address found.") + '</div>' +
            '<div class="section-label">Zip Code</div>' +
            '<div class="section-box">No zip code stored for this street yet.</div>' +
            '<div class="section-label">Availability Details</div>' +
            '<div class="section-box">No prototype parking data stored for this street yet.</div>';
        return;
    }}

    var segmentsHtml = data.segments.map(function(seg, index) {{
        var label = seg.status === "green" ? "Allowed parking section" : "Restricted section";
        return '<div class="legend-row">' +
               '<div class="swatch" style="background:' + getColor(seg.status) + ';"></div>' +
               '<div>Segment ' + (index + 1) + ': ' + label + ' — ' + seg.note + '</div>' +
               '</div>';
    }}).join("");

    document.getElementById("infoBox").innerHTML =
        '<div class="street-name">' + matchedKey + '</div>' +
        '<div class="section-label">Address</div>' +
        '<div class="section-box">' + (addressLabel || "Not available") + '</div>' +
        '<div class="section-label">Zip Code</div>' +
        '<div class="section-box">' + data.zipCode + '</div>' +
        '<div class="section-label">Meter Times</div>' +
        '<div class="section-box">' + data.meter + '</div>' +
        '<div class="section-label">Restrictions</div>' +
        '<div class="section-box">' + data.restrictions + '</div>' +
        '<div class="section-label">Street Cleaning</div>' +
        '<div class="section-box">' + (data.streetCleaning || "No street cleaning data stored for this street yet.") + '</div>' +
        '<div class="section-label">Valet / Tow / No Stopping</div>' +
        '<div class="section-box">' + data.valet + '<br><br>' + data.tow + '</div>' +
        '<div class="section-label">Segment Status</div>' +
        '<div class="section-box">' + segmentsHtml + '</div>';
}}

function sliceCoords(coords, startFraction, endFraction) {{
    if (!coords || coords.length < 2) return coords;

    var startIndex = Math.floor((coords.length - 1) * startFraction);
    var endIndex = Math.ceil((coords.length - 1) * endFraction);

    startIndex = Math.max(0, Math.min(startIndex, coords.length - 2));
    endIndex = Math.max(startIndex + 1, Math.min(endIndex, coords.length - 1));

    return coords.slice(startIndex, endIndex + 1);
}}

async function geocodeAddress(queryText) {{
    var url =
        "https://nominatim.openstreetmap.org/search?" +
        "format=jsonv2" +
        "&addressdetails=1" +
        "&limit=1" +
        "&bounded=1" +
        "&viewbox=-71.0585,42.3585,-71.0340,42.3445" +
        "&q=" + encodeURIComponent(queryText);

    let response = await fetch(url, {{
        headers: {{
            "Accept": "application/json"
        }}
    }});

    if (!response.ok) {{
        throw new Error("Address lookup failed.");
    }}

    let results = await response.json();
    if (!results || results.length === 0) {{
        return null;
    }}

    return results[0];
}}

function getStreetFromAddress(result) {{
    if (!result || !result.address) return null;

    return (
        result.address.road ||
        result.address.pedestrian ||
        result.address.footway ||
        result.address.cycleway ||
        result.address.path ||
        null
    );
}}

function addAddressMarker(lat, lon, label) {{
    clearMarker();
    addressMarker = L.marker([lat, lon]).addTo(map);
    addressMarker.bindPopup(label).openPopup();
}}

async function drawStreetAvailability(street, displayLabel) {{
    var statusBox = document.getElementById("searchStatus");

    var query =
        '[out:json][timeout:20];' +
        'way["highway"]["name"~"^' + street + '$", i](42.3445,-71.0585,42.3585,-71.0340);' +
        'out geom;';

    let response = await fetch("https://overpass-api.de/api/interpreter", {{
        method: "POST",
        body: query
    }});

    let data = await response.json();

    if (!data.elements || data.elements.length === 0) {{
        statusBox.innerHTML = "Address found, but no matching street geometry was found in this Seaport area.";
        updatePanel(street, displayLabel);
        return;
    }}

    var group = L.featureGroup();
    var matchedKey = getStreetKey(street);
    var rules = matchedKey ? parkingData[matchedKey] : null;

    data.elements.forEach(function(el) {{
        if (!el.geometry || el.geometry.length < 2) return;

        var coords = el.geometry.map(function(p) {{
            return [p.lat, p.lon];
        }});

        if (rules && rules.segments && rules.segments.length > 0) {{
            rules.segments.forEach(function(seg) {{
                var segmentCoords = sliceCoords(coords, seg.fractionStart, seg.fractionEnd);
                if (segmentCoords.length >= 2) {{
                    L.polyline(segmentCoords, {{
                        color: getColor(seg.status),
                        weight: 7,
                        opacity: 0.95,
                        lineCap: "round",
                        lineJoin: "round"
                    }}).bindPopup((matchedKey || street) + " — " + seg.note).addTo(group);
                }}
            }});
        }} else {{
            L.polyline(coords, {{
                color: "#16a34a",
                weight: 7,
                opacity: 0.95,
                lineCap: "round",
                lineJoin: "round"
            }}).bindPopup(street).addTo(group);
        }}
    }});

    if (group.getLayers().length === 0) {{
        statusBox.innerHTML = "Street geometry found no drawable segments.";
        updatePanel(street, displayLabel);
        return;
    }}

    group.addTo(map);
    activeLayer = group;

    var layers = [group];
    if (addressMarker) {{
        layers.push(addressMarker);
    }}

    var combo = L.featureGroup(layers);
    map.fitBounds(combo.getBounds(), {{ padding: [40, 40] }});

    statusBox.innerHTML = "Showing address pin and parking status for " + (matchedKey || street) + ".";
    updatePanel(street, displayLabel);
}}

async function searchStreet() {{
    var inputText = document.getElementById("search").value.trim();
    var statusBox = document.getElementById("searchStatus");

    clearLayer();
    clearMarker();

    if (!inputText) {{
        statusBox.innerHTML = "Enter an address.";
        return;
    }}

    statusBox.innerHTML = "Searching address...";

    try {{
        var geocodeResult = await geocodeAddress(inputText);

        if (!geocodeResult) {{
            statusBox.innerHTML = "Address not found in this Seaport area.";
            updatePanel(inputText, inputText);
            return;
        }}

        var lat = parseFloat(geocodeResult.lat);
        var lon = parseFloat(geocodeResult.lon);
        var addressLabel = geocodeResult.display_name || inputText;
        var street = getStreetFromAddress(geocodeResult);

        addAddressMarker(lat, lon, addressLabel);

        if (!street) {{
            statusBox.innerHTML = "Address found, but the street name could not be determined.";
            updatePanel(inputText, addressLabel);
            map.setView([lat, lon], 16);
            return;
        }}

        statusBox.innerHTML = "Address found. Loading street parking status...";
        await drawStreetAvailability(street, addressLabel);
    }} catch (error) {{
        statusBox.innerHTML = "Search failed. Try again.";
        console.error(error);
    }}
}}

setTimeout(function() {{
    map.invalidateSize();
}}, 200);

document.getElementById("search").addEventListener("keydown", function(e) {{
    if (e.key === "Enter") {{
        searchStreet();
    }}
}});
</script>

</body>
</html>
'''


def render_user_map_page() -> None:
    user = st.session_state.current_user
    top_left, top_right = st.columns([3, 1])

    with top_left:
        st.title("Boston Parking App")
        st.write(f"Welcome, {user['full_name']}")
        st.caption(f"Your user_id: {user['user_id']}")
        st.write("Seaport-only prototype")

    with top_right:
        if st.button("Log out", use_container_width=True):
            logout()
            st.rerun()

    now = datetime.now()
    current_date_text = now.strftime("%B %d, %Y")
    current_day_text = now.strftime("%A")
    current_time_text = now.strftime("%I:%M:%S %p")
    weather_label = get_simple_weather_label()

    components.html(
        build_map_html(
            current_date_text,
            current_day_text,
            current_time_text,
            weather_label,
            user["user_id"],
            user["username"],
        ),
        height=900,
        scrolling=True,
    )


def render_admin_dashboard() -> None:
    top_left, top_right = st.columns([3, 1])

    with top_left:
        st.title("Owner Dashboard")
        st.write("User account information")
    with top_right:
        if st.button("Log out", use_container_width=True):
            logout()
            st.rerun()

    st.warning("Prototype only: the owner username and password are hardcoded for demo use.")

    st.subheader("Registered Users")
    users_df = get_all_users_df()
    st.dataframe(users_df, use_container_width=True, hide_index=True)

    st.subheader("Most Searched")
    top_searches_df = get_top_searches_df()
    if top_searches_df.empty:
        st.info("No searches have been recorded yet.")
    else:
        st.dataframe(top_searches_df, use_container_width=True, hide_index=True)

    st.subheader("Recent Search History")
    recent_searches_df = get_recent_search_logs_df()
    if recent_searches_df.empty:
        st.info("No recent searches yet.")
    else:
        st.dataframe(recent_searches_df, use_container_width=True, hide_index=True)


def render_landing_page() -> None:
    st.title("Boston Parking App")
    st.write("Create an account to access the Seaport parking map, or sign in as the owner.")

    user_tab, existing_user_tab, admin_tab = st.tabs(["Create Account", "User Login", "Owner Login"])

    with user_tab:
        with st.form("create_account_form", clear_on_submit=False):
            full_name = st.text_input("Full Name", key="create_full_name")
            username = st.text_input("Username", key="create_username")
            email = st.text_input("Email", key="create_email")
            phone = st.text_input("Phone Number", key="create_phone")
            password = st.text_input("Password", type="password", key="create_password")

            email_valid = is_valid_email(email) if email.strip() else True
            phone_valid = is_valid_phone(phone) if phone.strip() else True

            if email.strip():
                if email_valid:
                    st.markdown("Email format: <span style='color:green;'>● Valid</span>", unsafe_allow_html=True)
                else:
                    st.markdown("Email format: <span style='color:red;'>● Invalid email format</span>", unsafe_allow_html=True)

            if phone.strip():
                if phone_valid:
                    st.markdown("Phone format: <span style='color:green;'>● Valid</span>", unsafe_allow_html=True)
                else:
                    st.markdown("Phone format: <span style='color:red;'>● Must be exactly 10 digits</span>", unsafe_allow_html=True)

            create_submitted = st.form_submit_button("Create Account")

        if create_submitted:
            if not all([full_name.strip(), username.strip(), email.strip(), phone.strip(), password.strip()]):
                st.error("Please fill in every field.")
            elif not is_valid_email(email):
                st.error("Please enter a valid email address.")
            elif not is_valid_phone(phone):
                st.error("Please enter a valid 10-digit phone number.")
            else:
                success, message, _ = create_user(full_name, username, email, phone, password)
                if success:
                    ok, user = authenticate_user(username, password)
                    if ok:
                        st.session_state.current_user = user
                        st.session_state.is_admin = False
                        st.session_state.app_view = "user_map"
                        st.success(message)
                        st.rerun()
                    else:
                        st.error("Account was created, but login failed.")
                else:
                    st.error(message)

    with existing_user_tab:
        with st.form("user_login_form"):
            login_username = st.text_input("Username", key="user_login_username")
            login_password = st.text_input("Password", type="password", key="user_login_password")
            user_login_submitted = st.form_submit_button("Log In")

        if user_login_submitted:
            ok, user = authenticate_user(login_username, login_password)
            if ok:
                st.session_state.current_user = user
                st.session_state.is_admin = False
                st.session_state.app_view = "user_map"
                st.success("Logged in successfully.")
                st.rerun()
            else:
                st.error("Invalid username or password.")

    with admin_tab:
        with st.form("admin_login_form"):
            admin_username = st.text_input("Owner Username")
            admin_password = st.text_input("Owner Password", type="password")
            admin_submitted = st.form_submit_button("Owner Log In")

        if admin_submitted:
            if admin_username.lower() == ADMIN_USERNAME and admin_password == ADMIN_PASSWORD:
                st.session_state.current_user = {
                    "username": ADMIN_USERNAME,
                    "full_name": "Admin",
                    "user_id": "0000000000",
                }
                st.session_state.is_admin = True
                st.session_state.app_view = "admin_dashboard"
                st.success("Owner login successful.")
                st.rerun()
            else:
                st.error("Invalid owner credentials.")


init_db()
ensure_session_defaults()

if st.session_state.app_view == "user_map":
    render_user_map_page()
elif st.session_state.app_view == "admin_dashboard":
    render_admin_dashboard()
else:
    render_landing_page()