"""Reference tables for the area filters: states, the conterminous US, HUC-2 regions."""

from __future__ import annotations

# FIPS state code (what monitoring-locations returns as state_code) -> (postal, name).
STATES: dict[str, tuple[str, str]] = {
    "01": ("AL", "Alabama"),
    "02": ("AK", "Alaska"),
    "04": ("AZ", "Arizona"),
    "05": ("AR", "Arkansas"),
    "06": ("CA", "California"),
    "08": ("CO", "Colorado"),
    "09": ("CT", "Connecticut"),
    "10": ("DE", "Delaware"),
    "11": ("DC", "District of Columbia"),
    "12": ("FL", "Florida"),
    "13": ("GA", "Georgia"),
    "15": ("HI", "Hawaii"),
    "16": ("ID", "Idaho"),
    "17": ("IL", "Illinois"),
    "18": ("IN", "Indiana"),
    "19": ("IA", "Iowa"),
    "20": ("KS", "Kansas"),
    "21": ("KY", "Kentucky"),
    "22": ("LA", "Louisiana"),
    "23": ("ME", "Maine"),
    "24": ("MD", "Maryland"),
    "25": ("MA", "Massachusetts"),
    "26": ("MI", "Michigan"),
    "27": ("MN", "Minnesota"),
    "28": ("MS", "Mississippi"),
    "29": ("MO", "Missouri"),
    "30": ("MT", "Montana"),
    "31": ("NE", "Nebraska"),
    "32": ("NV", "Nevada"),
    "33": ("NH", "New Hampshire"),
    "34": ("NJ", "New Jersey"),
    "35": ("NM", "New Mexico"),
    "36": ("NY", "New York"),
    "37": ("NC", "North Carolina"),
    "38": ("ND", "North Dakota"),
    "39": ("OH", "Ohio"),
    "40": ("OK", "Oklahoma"),
    "41": ("OR", "Oregon"),
    "42": ("PA", "Pennsylvania"),
    "44": ("RI", "Rhode Island"),
    "45": ("SC", "South Carolina"),
    "46": ("SD", "South Dakota"),
    "47": ("TN", "Tennessee"),
    "48": ("TX", "Texas"),
    "49": ("UT", "Utah"),
    "50": ("VT", "Vermont"),
    "51": ("VA", "Virginia"),
    "53": ("WA", "Washington"),
    "54": ("WV", "West Virginia"),
    "55": ("WI", "Wisconsin"),
    "56": ("WY", "Wyoming"),
    "60": ("AS", "American Samoa"),
    "64": ("FM", "Federated States of Micronesia"),
    "66": ("GU", "Guam"),
    "68": ("MH", "Marshall Islands"),
    "69": ("MP", "Northern Mariana Islands"),
    "70": ("PW", "Palau"),
    "72": ("PR", "Puerto Rico"),
    "78": ("VI", "U.S. Virgin Islands"),
}
# USGS also has sites with codes 90-96 (Canadian provinces, e.g. 96 = British Columbia,
# border gauges) and 00/86: those have no state here and only show under scope "all".
POSTAL_TO_NAME = {postal: name for postal, name in STATES.values()}

# The 48 states the published nitrate study queried, one request each (no DC).
STUDY_STATES = tuple(
    sorted(set(POSTAL_TO_NAME) - {"DC", "AK", "HI", "AS", "FM", "GU", "MH", "MP", "PW", "PR", "VI"})
)
# The conterminous US ("lower 48") plus DC: what the research maps show.
CONUS = frozenset(STUDY_STATES) | {"DC"}

# Watershed Boundary Dataset regions. HUC-2 is the first two digits of a site's HUC.
HUC2_NAMES: dict[str, str] = {
    "01": "New England",
    "02": "Mid Atlantic",
    "03": "South Atlantic-Gulf",
    "04": "Great Lakes",
    "05": "Ohio",
    "06": "Tennessee",
    "07": "Upper Mississippi",
    "08": "Lower Mississippi",
    "09": "Souris-Red-Rainy",
    "10": "Missouri",
    "11": "Arkansas-White-Red",
    "12": "Texas-Gulf",
    "13": "Rio Grande",
    "14": "Upper Colorado",
    "15": "Lower Colorado",
    "16": "Great Basin",
    "17": "Pacific Northwest",
    "18": "California",
    "19": "Alaska",
    "20": "Hawaii",
    "21": "Caribbean",
    "22": "South Pacific",
}
