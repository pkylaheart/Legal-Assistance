"""
Fixed lists used across the site (practice areas, barangays, office schedule).
Edit these lists to change what appears on the website.
"""
import datetime

PRACTICE_AREAS = [
    {
        "slug": "family-law",
        "name": "Family Law",
        "icon": "family",
        "color": "#ffd59e",
        "desc": "Help with problems inside the family, like separation, children, and support.",
        "items": ["Annulment and legal separation", "Child custody and visitation", "Child support", "Adoption"],
    },
    {
        "slug": "labor-and-employment-law",
        "name": "Labor and Employment Law",
        "icon": "labor",
        "color": "#ffe29a",
        "desc": "Help for workers who have problems with their employer.",
        "items": ["Unpaid salary or final pay", "Illegal dismissal (fired without reason)", "13th month pay and benefits", "Employment contracts"],
    },
    {
        "slug": "property-and-real-estate-law",
        "name": "Property and Real Estate Law",
        "icon": "property",
        "color": "#ffd2a8",
        "desc": "Help with land, houses, and rentals.",
        "items": ["Land titles and ownership", "Boundary disputes with neighbors", "Eviction and rental problems", "Buying or selling property"],
    },
    {
        "slug": "civil-law",
        "name": "Civil Law",
        "icon": "civil",
        "color": "#cfe0f7",
        "desc": "Help with private disputes between people or businesses.",
        "items": ["Unpaid debts and collection", "Breach of contract", "Small claims", "Damages"],
    },
    {
        "slug": "womens-rights",
        "name": "Women's Rights",
        "icon": "women",
        "color": "#f7c9de",
        "desc": "Help for women facing abuse, harassment, or discrimination.",
        "items": ["Violence against women and children (RA 9262)", "Sexual harassment (Safe Spaces Act)", "Protection orders", "Workplace discrimination"],
    },
    {
        "slug": "criminal-law",
        "name": "Criminal Law",
        "icon": "criminal",
        "color": "#e3d5fa",
        "desc": "Help if you are a victim of a crime or accused of one.",
        "items": ["Filing a criminal complaint", "Theft, estafa, and scams", "Threats and physical injuries", "Questions about bail"],
    },
]

AREA_CHOICES = [(a["name"], a["name"]) for a in PRACTICE_AREAS] + [("Not sure", "Not sure")]

BARANGAYS = [
    "Barangay 1 (Poblacion)", "Barangay 2 (Poblacion)", "Barangay 3 (Poblacion)", "Barangay 4 (Poblacion)",
    "Barangay 5 (Poblacion)", "Barangay 6 (Poblacion)", "Barangay 7 (Poblacion)", "Barangay 8 (Poblacion)",
    "Barangay 9 (Poblacion)", "Barangay 10 (Poblacion)", "Barangay 11 (Poblacion)",
    "Barra", "Bocohan", "Cotta", "Dalahican", "Domoit", "Gulang-Gulang", "Ibabang Dupay", "Ibabang Iyam",
    "Ibabang Talim", "Ilayang Dupay", "Ilayang Iyam", "Ilayang Talim", "Isabang", "Market View",
    "Mayao Castillo", "Mayao Crossing", "Mayao Kanluran", "Mayao Parada", "Mayao Silangan",
    "Ransohan", "Salinas", "Talao-Talao",
]
BARANGAY_CHOICES = [(b, b) for b in BARANGAYS]  # old list, kept for reference


# Cities and towns people can pick when they sign up (same lists as the design prototype).
TOWNS = [
    ("Quezon", [
        "Lucena City", "Tayabas City", "Agdangan", "Alabat",
        "Atimonan", "Buenavista", "Burdeos", "Calauag",
        "Candelaria", "Catanauan", "Dolores", "General Luna",
        "General Nakar", "Guinayangan", "Gumaca", "Infanta",
        "Jomalig", "Lopez", "Lucban", "Macalelon",
        "Mauban", "Mulanay", "Padre Burgos", "Pagbilao",
        "Panukulan", "Patnanungan", "Perez", "Pitogo",
        "Plaridel", "Polillo", "Quezon", "Real",
        "Sampaloc", "San Andres", "San Antonio", "San Francisco",
        "San Narciso", "Sariaya", "Tagkawayan", "Tiaong",
        "Unisan",
    ]),
    ("Laguna", [
        "Alaminos", "Bay", "Biñan City", "Cabuyao City",
        "Calamba City", "Calauan", "Cavinti", "Famy",
        "Kalayaan", "Liliw", "Los Baños", "Luisiana",
        "Lumban", "Mabitac", "Magdalena", "Majayjay",
        "Nagcarlan", "Paete", "Pagsanjan", "Pakil",
        "Pangil", "Pila", "Rizal", "San Pablo City",
        "San Pedro City", "Santa Cruz", "Santa Maria", "Santa Rosa City",
        "Siniloan", "Victoria",
    ]),
    ("Batangas", [
        "Agoncillo", "Alitagtag", "Balayan", "Balete",
        "Batangas City", "Bauan", "Calaca City", "Calatagan",
        "Cuenca", "Ibaan", "Laurel", "Lemery",
        "Lian", "Lipa City", "Lobo", "Mabini",
        "Malvar", "Mataasnakahoy", "Nasugbu", "Padre Garcia",
        "Rosario", "San Jose", "San Juan", "San Luis",
        "San Nicolas", "San Pascual", "Santa Teresita", "Santo Tomas City",
        "Taal", "Talisay", "Tanauan City", "Taysan",
        "Tingloy", "Tuy",
    ]),
    ("Metro Manila", [
        "Caloocan", "Las Piñas", "Makati", "Malabon",
        "Mandaluyong", "Manila", "Marikina", "Muntinlupa",
        "Navotas", "Parañaque", "Pasay", "Pasig",
        "Pateros", "Quezon City", "San Juan", "Taguig",
        "Valenzuela",
    ]),
]
# Saved as "Lucena City, Quezon". Grouped by province for the dropdown.
TOWN_CHOICES = [(prov, [(f"{t}, {prov}", t) for t in lst]) for prov, lst in TOWNS]
VALID_TOWNS = {value for _, group in TOWN_CHOICES for value, _ in group}

# Office hours: Monday to Friday, 9:00 AM - 5:00 PM. Closed on weekends and holidays.
# Same list as the prototype's ID dropdown ("Type of ID")
ID_TYPES = ["PhilSys National ID", "Driver's license", "Passport", "UMID", "Postal ID", "Voter's ID", "PRC ID",
            "Senior Citizen ID", "PWD ID"]

TIME_SLOTS = ["9:00 AM", "10:00 AM", "11:00 AM", "1:00 PM", "2:00 PM", "3:00 PM", "4:00 PM"]
TIME_CHOICES = [(t, t) for t in TIME_SLOTS]

HOLIDAYS = {
    datetime.date(2026, 11, 30): "Bonifacio Day",
    datetime.date(2026, 12, 8): "Feast of the Immaculate Conception",
    datetime.date(2026, 12, 24): "Christmas Eve",
    datetime.date(2026, 12, 25): "Christmas Day",
    datetime.date(2026, 12, 30): "Rizal Day",
    datetime.date(2026, 12, 31): "New Year's Eve",
    datetime.date(2027, 1, 1): "New Year's Day",
    datetime.date(2027, 2, 25): "EDSA Anniversary",
    datetime.date(2027, 4, 9): "Araw ng Kagitingan",
}


def get_area(slug):
    for area in PRACTICE_AREAS:
        if area["slug"] == slug:
            return area
    return None


# Home page "Questions people ask" (same wording as the design prototype)
HOME_FAQS = [
    ("Is it free?", "Yes. Asking a question, filing a complaint and booking a consultation with Atty. Shine are all free."),
    ("Who can ask for help?", "Anyone with a free account. Most people we help live in Lucena and nearby towns in Quezon."),
    ("Why do I need to verify my ID?", "It stops fake and spam bookings so real people get the open slots. You only do it once."),
    ("How long before I get a reply?", "Staff usually reply within 1 to 2 working days. You will see the reply in Messages."),
    ("Can I meet Atty. Shine online?", "Yes. When booking, choose Online. Staff will send you a video call link once it is confirmed."),
    ("What should I bring to my appointment?", "One valid ID and any papers about your concern, like contracts, receipts, messages or photos."),
]
