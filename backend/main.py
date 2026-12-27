import os
import hashlib
from datetime import datetime, timedelta, timezone
from typing import Optional

from dotenv import load_dotenv
from fastapi import FastAPI, Depends, HTTPException, status
from fastapi.middleware.cors import CORSMiddleware
from fastapi.security import HTTPBearer, HTTPAuthorizationCredentials
from jose import jwt, JWTError
from pydantic import BaseModel
from sqlalchemy.orm import Session

from models import get_db, init_db, User, Ticket, AuditLog
from sla_engine import calculate_priority_and_sla, SLA_HOURS_MAP

load_dotenv()

JWT_SECRET = os.getenv("JWT_SECRET", "rahasia_super_aman_2026")
JWT_ALGORITHM = "HS256"
ACCESS_TOKEN_EXPIRE_HOURS = 24

app = FastAPI(title="Smart IT Helpdesk API", version="1.0.0")

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

security = HTTPBearer()


def hash_password(password: str) -> str:
    return hashlib.sha256(password.encode("utf-8")).hexdigest()


def verify_password(password: str, hashed: str) -> bool:
    return hash_password(password) == hashed or password == hashed


def create_access_token(data: dict) -> str:
    to_encode = data.copy()
    expire = datetime.now(timezone.utc) + timedelta(hours=ACCESS_TOKEN_EXPIRE_HOURS)
    to_encode.update({"exp": expire})
    return jwt.encode(to_encode, JWT_SECRET, algorithm=JWT_ALGORITHM)


def get_current_user(
    credentials: HTTPAuthorizationCredentials = Depends(security),
    db: Session = Depends(get_db),
) -> User:
    token = credentials.credentials
    try:
        payload = jwt.decode(token, JWT_SECRET, algorithms=[JWT_ALGORITHM])
        user_id = payload.get("sub")
        if user_id is None:
            raise HTTPException(status_code=401, detail="Token tidak valid")
    except JWTError:
        raise HTTPException(status_code=401, detail="Token tidak valid atau kadaluarsa")

    user = db.query(User).filter(User.id == int(user_id)).first()
    if not user:
        raise HTTPException(status_code=401, detail="User tidak ditemukan")
    return user


def user_response(user: User) -> dict:
    return {
        "id": user.id,
        "name": user.name,
        "email": user.email,
        "role": user.role,
        "is_demo": user.is_demo,
    }


def serialize_ticket(t: Ticket) -> dict:
    return {
        "id": t.id,
        "ticket_code": t.ticket_code,
        "title": t.title,
        "description": t.description,
        "category": t.category,
        "impact": t.impact,
        "urgency": t.urgency,
        "priority": t.priority,
        "status": t.status,
        "sla_hours": t.sla_hours,
        "sla_deadline": t.sla_deadline.isoformat() if t.sla_deadline else None,
        "is_demo": t.is_demo,
        "created_by": t.created_by,
        "assigned_to": t.assigned_to,
        "created_at": t.created_at.isoformat() if t.created_at else None,
        "updated_at": t.updated_at.isoformat() if t.updated_at else None,
    }


def generate_ticket_code(db: Session) -> str:
    year = datetime.now(timezone.utc).year
    last_ticket = db.query(Ticket).order_by(Ticket.id.desc()).first()
    next_num = (last_ticket.id + 1) if last_ticket else 1
    return f"TKT-{year}-{next_num:04d}"


# --- Pydantic Schemas ---
class LoginRequest(BaseModel):
    email: str
    password: str


class TicketCreate(BaseModel):
    title: str
    description: str
    impact: str = "individual"
    urgency: str = "medium"


class TicketUpdate(BaseModel):
    title: str
    description: str


class StatusUpdate(BaseModel):
    status: str


class PriorityOverride(BaseModel):
    priority: str
    reason: str


@app.on_event("startup")
def on_startup():
    init_db()


@app.get("/")
def root():
    return {"message": "Smart IT Helpdesk API is running!"}


# --- Auth Endpoints ---
@app.post("/api/auth/login")
def login(req: LoginRequest, db: Session = Depends(get_db)):
    user = db.query(User).filter(User.email == req.email).first()
    if not user or not verify_password(req.password, user.password_hash):
        raise HTTPException(status_code=401, detail="Email atau password salah")

    token = create_access_token({"sub": str(user.id), "role": user.role, "is_demo": user.is_demo})
    return {"access_token": token, "token_type": "bearer", "user": user_response(user)}

class RegisterRequest(BaseModel):
    name: str
    email: str
    password: str


@app.post("/api/auth/register", status_code=status.HTTP_201_CREATED)
def register(req: RegisterRequest, db: Session = Depends(get_db)):
    if db.query(User).filter(User.email == req.email).first():
        raise HTTPException(status_code=400, detail="Email sudah terdaftar")

    user = User(
        name=req.name.strip(),
        email=req.email.strip().lower(),
        password_hash=hash_password(req.password),
        role="employee",   # Default role untuk pendaftar baru
        is_demo=False,     # Terpisah dari data demo
    )
    db.add(user)
    db.commit()
    db.refresh(user)

    token = create_access_token({"sub": str(user.id), "role": user.role, "is_demo": user.is_demo})
    return {"access_token": token, "token_type": "bearer", "user": user_response(user)}


@app.post("/api/auth/demo/{role}")
def demo_login(role: str, db: Session = Depends(get_db)):
    if role not in ["employee", "technician", "manager"]:
        raise HTTPException(status_code=400, detail="Role tidak valid")

    user = db.query(User).filter(User.role == role, User.is_demo == True).first()
    if not user:
        user = db.query(User).filter(User.role == role).first()
    if not user:
        raise HTTPException(status_code=404, detail=f"Akun demo untuk role '{role}' belum tersedia")

    token = create_access_token({"sub": str(user.id), "role": user.role, "is_demo": user.is_demo})
    return {"access_token": token, "token_type": "bearer", "user": user_response(user)}


# --- Tickets CRUD (Terisolasi berdasarkan is_demo) ---
@app.get("/api/tickets")
def list_tickets(
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    query = db.query(Ticket).filter(Ticket.is_demo == current_user.is_demo)
    if current_user.role == "employee":
        query = query.filter(Ticket.created_by == current_user.id)

    tickets = query.order_by(Ticket.sla_deadline.asc()).all()
    return [serialize_ticket(t) for t in tickets]


@app.post("/api/tickets", status_code=status.HTTP_201_CREATED)
def create_ticket(
    req: TicketCreate,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    sla = calculate_priority_and_sla(req.title, req.description, req.impact, req.urgency)
    ticket = Ticket(
        ticket_code=generate_ticket_code(db),
        title=req.title,
        description=req.description,
        category=sla["category"],
        impact=req.impact,
        urgency=req.urgency,
        priority=sla["priority"],
        status="Open",
        sla_hours=sla["sla_hours"],
        sla_deadline=sla["sla_deadline"],
        is_demo=current_user.is_demo,
        created_by=current_user.id,
    )
    db.add(ticket)
    db.commit()
    db.refresh(ticket)

    db.add(AuditLog(
        ticket_id=ticket.id,
        actor_id=current_user.id,
        action="CREATED",
        old_value=None,
        new_value=f"{ticket.priority} ({ticket.category})",
        note=f"Tiket dibuat oleh {current_user.name} dengan SLA {ticket.sla_hours} jam",
    ))
    db.commit()
    return serialize_ticket(ticket)


@app.put("/api/tickets/{ticket_id}")
def edit_ticket(
    ticket_id: int,
    req: TicketUpdate,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    if current_user.role not in ["technician", "manager"]:
        raise HTTPException(status_code=403, detail="Hanya teknisi atau manager yang dapat mengedit tiket")

    ticket = db.query(Ticket).filter(
        Ticket.id == ticket_id,
        Ticket.is_demo == current_user.is_demo,
    ).first()
    if not ticket:
        raise HTTPException(status_code=404, detail="Tiket tidak ditemukan")

    old_title = ticket.title
    ticket.title = req.title
    ticket.description = req.description

    db.add(AuditLog(
        ticket_id=ticket.id,
        actor_id=current_user.id,
        action="EDITED",
        old_value=old_title[:100],
        new_value=req.title[:100],
        note=f"Isi tiket diperbarui oleh {current_user.name}",
    ))
    db.commit()
    db.refresh(ticket)
    return serialize_ticket(ticket)


@app.patch("/api/tickets/{ticket_id}/status")
def update_status(
    ticket_id: int,
    req: StatusUpdate,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    if current_user.role not in ["technician", "manager"]:
        raise HTTPException(status_code=403, detail="Hanya teknisi atau manager yang dapat mengubah status")

    ticket = db.query(Ticket).filter(
        Ticket.id == ticket_id,
        Ticket.is_demo == current_user.is_demo,
    ).first()
    if not ticket:
        raise HTTPException(status_code=404, detail="Tiket tidak ditemukan")

    old_status = ticket.status
    ticket.status = req.status
    if not ticket.assigned_to and current_user.role == "technician":
        ticket.assigned_to = current_user.id

    db.add(AuditLog(
        ticket_id=ticket.id,
        actor_id=current_user.id,
        action="STATUS_CHANGED",
        old_value=old_status,
        new_value=req.status,
        note=f"Diubah oleh {current_user.name}",
    ))
    db.commit()
    db.refresh(ticket)
    return serialize_ticket(ticket)


@app.patch("/api/tickets/{ticket_id}/priority")
def override_priority(
    ticket_id: int,
    req: PriorityOverride,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    if current_user.role not in ["technician", "manager"]:
        raise HTTPException(status_code=403, detail="Hanya teknisi atau manager yang dapat override prioritas")
    if req.priority not in SLA_HOURS_MAP:
        raise HTTPException(status_code=400, detail="Prioritas tidak valid")

    ticket = db.query(Ticket).filter(
        Ticket.id == ticket_id,
        Ticket.is_demo == current_user.is_demo,
    ).first()
    if not ticket:
        raise HTTPException(status_code=404, detail="Tiket tidak ditemukan")

    old_priority = ticket.priority
    ticket.priority = req.priority
    ticket.sla_hours = SLA_HOURS_MAP[req.priority]
    ticket.sla_deadline = datetime.now(timezone.utc) + timedelta(hours=ticket.sla_hours)

    db.add(AuditLog(
        ticket_id=ticket.id,
        actor_id=current_user.id,
        action="PRIORITY_OVERRIDE",
        old_value=old_priority,
        new_value=req.priority,
        note=req.reason,
    ))
    db.commit()
    db.refresh(ticket)
    return serialize_ticket(ticket)


@app.delete("/api/tickets/{ticket_id}")
def delete_ticket(
    ticket_id: int,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    if current_user.role not in ["technician", "manager"]:
        raise HTTPException(status_code=403, detail="Hanya teknisi atau manager yang dapat menghapus tiket")

    ticket = db.query(Ticket).filter(
        Ticket.id == ticket_id,
        Ticket.is_demo == current_user.is_demo,
    ).first()
    if not ticket:
        raise HTTPException(status_code=404, detail="Tiket tidak ditemukan")

    code = ticket.ticket_code
    db.delete(ticket)
    db.commit()
    return {"message": f"Tiket {code} berhasil dihapus"}


# --- Audit Logs ---
@app.get("/api/tickets/{ticket_id}/audit-logs")
def get_audit_logs(
    ticket_id: int,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    ticket = db.query(Ticket).filter(
        Ticket.id == ticket_id,
        Ticket.is_demo == current_user.is_demo,
    ).first()
    if not ticket:
        raise HTTPException(status_code=404, detail="Tiket tidak ditemukan")

    logs = (
        db.query(AuditLog)
        .filter(AuditLog.ticket_id == ticket_id)
        .order_by(AuditLog.created_at.desc())
        .all()
    )
    return [
        {
            "id": l.id,
            "action": l.action,
            "old_value": l.old_value,
            "new_value": l.new_value,
            "note": l.note,
            "created_at": l.created_at.isoformat() if l.created_at else None,
        }
        for l in logs
    ]


# --- Dashboard Stats (Khusus Manager) ---
@app.get("/api/dashboard/stats")
def dashboard_stats(
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    if current_user.role != "manager":
        raise HTTPException(status_code=403, detail="Hanya IT Manager yang dapat mengakses statistik")

    tickets = db.query(Ticket).filter(Ticket.is_demo == current_user.is_demo).all()
    now = datetime.now(timezone.utc)

    def is_breached(t):
        if t.status == "Resolved" or not t.sla_deadline:
            return False
        deadline = t.sla_deadline
        if deadline.tzinfo is None:
            deadline = deadline.replace(tzinfo=timezone.utc)
        return deadline < now

    return {
        "total_tickets": len(tickets),
        "open": sum(1 for t in tickets if t.status == "Open"),
        "in_progress": sum(1 for t in tickets if t.status == "In Progress"),
        "resolved": sum(1 for t in tickets if t.status == "Resolved"),
        "breached_sla": sum(1 for t in tickets if is_breached(t)),
    }

class RoleUpdate(BaseModel):
    role: str
@app.get("/api/users")
def list_users(
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    if current_user.role != "manager":
        raise HTTPException(status_code=403, detail="Hanya IT Manager yang dapat melihat daftar user")

    users = (
        db.query(User)
        .filter(User.is_demo == current_user.is_demo)
        .order_by(User.created_at.desc())
        .all()
    )
    return [user_response(u) for u in users]


@app.patch("/api/users/{user_id}/role")
def update_user_role(
    user_id: int,
    req: RoleUpdate,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    if current_user.role != "manager":
        raise HTTPException(status_code=403, detail="Hanya IT Manager yang dapat mengubah jabatan")
    if req.role not in ["employee", "technician", "manager"]:
        raise HTTPException(status_code=400, detail="Jabatan tidak valid")

    user = db.query(User).filter(
        User.id == user_id,
        User.is_demo == current_user.is_demo,
    ).first()
    if not user:
        raise HTTPException(status_code=404, detail="User tidak ditemukan")
    if user.id == current_user.id and req.role != "manager":
        raise HTTPException(status_code=400, detail="Tidak bisa menurunkan jabatan akun sendiri")

    user.role = req.role
    db.commit()
    db.refresh(user)
    return user_response(user)