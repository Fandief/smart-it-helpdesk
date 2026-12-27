from datetime import datetime, timedelta, timezone

PRIORITY_MATRIX = {
    ("company", "low"): "High",
    ("company", "medium"): "Critical",
    ("company", "high"): "Critical",
    ("department", "low"): "Medium",
    ("department", "medium"): "High",
    ("department", "high"): "Critical",
    ("individual", "low"): "Low",
    ("individual", "medium"): "Medium",
    ("individual", "high"): "High",
}

PRIORITY_ORDER = {"Low": 1, "Medium": 2, "High": 3, "Critical": 4}

SLA_HOURS_MAP = {
    "Critical": 2,
    "High": 4,
    "Medium": 12,
    "Low": 24,
}

CRITICAL_KEYWORDS = [
    "server down", "database", "erp mati", "tidak bisa login semua",
    "security breach", "ransomware", "data hilang", "down total"
]
HIGH_KEYWORDS = ["wifi", "jaringan", "vpn", "terkunci", "email direksi", "internet mati"]
MEDIUM_KEYWORDS = ["printer", "install", "instalasi", "lambat", "error", "office"]

CATEGORY_KEYWORDS = {
    "Network": ["wifi", "jaringan", "vpn", "internet", "lan", "koneksi", "router"],
    "Hardware": ["printer", "mouse", "keyboard", "monitor", "laptop", "pc", "kabel"],
    "Access": ["password", "login", "akun", "terkunci", "akses", "permission", "email"],
    "Software": ["erp", "excel", "office", "aplikasi", "crash", "bug", "install", "database"],
}

def detect_category(text: str) -> str:
    lower = text.lower()
    for category, keywords in CATEGORY_KEYWORDS.items():
        if any(kw in lower for kw in keywords):
            return category
    return "Software"

def calculate_priority_and_sla(title: str, description: str, impact: str, urgency: str):
    combined_text = f"{title} {description}".lower()

    # 1. Hitung prioritas dasar dari matriks Impact × Urgency
    base_priority = PRIORITY_MATRIX.get((impact, urgency), "Medium")

    # 2. Deteksi eskalasi otomatis dari kata kunci
    detected_priority = "Low"
    if any(kw in combined_text for kw in CRITICAL_KEYWORDS):
        detected_priority = "Critical"
    elif any(kw in combined_text for kw in HIGH_KEYWORDS):
        detected_priority = "High"
    elif any(kw in combined_text for kw in MEDIUM_KEYWORDS):
        detected_priority = "Medium"

    # Ambil prioritas yang lebih tinggi (hybrid)
    final_priority = (
        detected_priority
        if PRIORITY_ORDER[detected_priority] > PRIORITY_ORDER[base_priority]
        else base_priority
    )

    sla_hours = SLA_HOURS_MAP[final_priority]
    sla_deadline = datetime.now(timezone.utc) + timedelta(hours=sla_hours)
    auto_category = detect_category(combined_text)

    return {
        "priority": final_priority,
        "sla_hours": sla_hours,
        "sla_deadline": sla_deadline,
        "category": auto_category,
    }