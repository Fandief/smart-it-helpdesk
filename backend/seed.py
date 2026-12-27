from datetime import datetime, timedelta, timezone
from passlib.context import CryptContext
from models import SessionLocal, init_db, User, Ticket, AuditLog

pwd_context = CryptContext(schemes=["bcrypt"], deprecated="auto")

def hash_password(password: str) -> str:
    return pwd_context.hash(password)

def run_seed():
    init_db()
    db = SessionLocal()

    # Cek jika sudah pernah di-seed
    if db.query(User).count() > 0:
        print("Database sudah berisi data. Skip seeding.")
        db.close()
        return

    now = datetime.now(timezone.utc)

    # 1. Buat 3 akun demo
    employee = User(
        name="Budi Santoso (Karyawan)",
        email="karyawan@demo.com",
        password_hash=hash_password("demo123"),
        role="employee",
        department="Finance",
        is_demo=True,
    )
    tech = User(
        name="Andi Wijaya (IT Support)",
        email="teknisi@demo.com",
        password_hash=hash_password("demo123"),
        role="technician",
        department="IT Infrastructure",
        is_demo=True,
    )
    manager = User(
        name="Siti Rahma (IT Manager)",
        email="manager@demo.com",
        password_hash=hash_password("demo123"),
        role="manager",
        department="IT Management",
        is_demo=True,
    )

    db.add_all([employee, tech, manager])
    db.commit()
    db.refresh(employee)
    db.refresh(tech)
    db.refresh(manager)

    # 2. Data dummy tiket realistis (campuran status & SLA)
    sample_tickets = [
        ("Server absensi tidak bisa diakses sejak pagi", "Seluruh karyawan tidak bisa melakukan clock-in.", "Software", "company", "high", "Critical", "Open", 2, 1),
        ("Database ERP error 500 saat closing bulanan", "Tim Finance tidak bisa input jurnal.", "Software", "department", "high", "Critical", "In Progress", 2, 0.5),
        ("Wi-Fi lantai 2 mati total", "Tidak ada koneksi internet di ruang rapat dan finance.", "Network", "department", "medium", "High", "In Progress", 4, 2),
        ("Akun email direksi terkunci", "Muncul peringatan terlalu banyak percobaan login.", "Access", "individual", "high", "High", "Open", 4, 3),
        ("Printer ruang HRD paper jam berulang", "Sudah dicoba restart tetap error E03.", "Hardware", "department", "low", "Medium", "Open", 12, 8),
        ("Instalasi Microsoft Office di laptop baru", "Laptop staf admin baru belum ada lisensi Office.", "Software", "individual", "medium", "Medium", "Resolved", 12, -2),
        ("Request ganti mouse wireless", "Scroll mouse sudah rusak dan loncat-loncat.", "Hardware", "individual", "low", "Low", "Open", 24, 20),
        ("VPN sering disconnect saat WFH", "Putus setiap 10 menit sekali.", "Network", "individual", "medium", "High", "Resolved", 4, -5),
        ("Lupa password login portal karyawan", "Perlu reset password sementara.", "Access", "individual", "low", "Low", "Resolved", 24, -10),
        ("Monitor kedua tidak terdeteksi HDMI", "Kabel HDMI sudah dicoba di laptop lain tetap mati.", "Hardware", "individual", "medium", "Medium", "In Progress", 12, 4),
    ]

    for idx, (title, desc, cat, impact, urgency, prio, status, sla_hrs, hours_offset) in enumerate(sample_tickets, start=1):
        created_at = now - timedelta(hours=sla_hrs - hours_offset) if hours_offset > 0 else now - timedelta(hours=sla_hrs + 4)
        deadline = created_at + timedelta(hours=sla_hrs)
        resolved_at = now - timedelta(hours=1) if status == "Resolved" else None

        ticket = Ticket(
            ticket_code=f"TKT-2026-{idx:04d}",
            title=title,
            description=desc,
            category=cat,
            impact=impact,
            urgency=urgency,
            priority=prio,
            status=status,
            sla_hours=sla_hrs,
            sla_deadline=deadline,
            created_at=created_at,
            updated_at=created_at,
            resolved_at=resolved_at,
            reporter_id=employee.id,
            assignee_id=tech.id if status in ["In Progress", "Resolved"] else None,
        )
        db.add(ticket)
        db.commit()
        db.refresh(ticket)

        db.add(AuditLog(
            ticket_id=ticket.id,
            actor_id=employee.id,
            action="CREATED",
            old_value=None,
            new_value=f"Open ({prio})",
            note="Tiket dibuat melalui sistem otomatis.",
            created_at=created_at,
        ))
        if status in ["In Progress", "Resolved"]:
            db.add(AuditLog(
                ticket_id=ticket.id,
                actor_id=tech.id,
                action="STATUS_CHANGED",
                old_value="Open",
                new_value=status,
                note=f"Tiket ditangani oleh {tech.name}.",
                created_at=created_at + timedelta(minutes=20),
            ))
        db.commit()

    print("Berhasil seeding 3 akun demo dan 10 tiket realistis!")
    db.close()

if __name__ == "__main__":
    run_seed()