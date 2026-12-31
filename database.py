import os
from datetime import datetime
from sqlalchemy import create_engine, Column, Integer, String, Float, Boolean, DateTime, text
from sqlalchemy.orm import declarative_base, sessionmaker
from passlib.context import CryptContext
from dotenv import load_dotenv

load_dotenv()

DATABASE_URL = "sqlite:///./goodlock.db"
engine = create_engine(DATABASE_URL, connect_args={"check_same_thread": False})
SessionLocal = sessionmaker(autocommit=False, autoflush=False, bind=engine)
Base = declarative_base()

pwd_context = CryptContext(schemes=["bcrypt"], deprecated="auto")

class User(Base):
    __tablename__ = "users"
    id = Column(Integer, primary_key=True, index=True)
    email = Column(String, unique=True, index=True)
    hashed_password = Column(String)
    is_manager = Column(Boolean, default=False)
    balance = Column(Float, default=0.0)
    snake_name = Column(String, default="Jugador")
    snake_color = Column(String, default="#00ff88")
    # KYC: 'pending', 'verified', 'rejected', 'none'
    kyc_status = Column(String, default="none")
    kyc_cedula = Column(String, unique=True, index=True, nullable=True)
    kyc_id_photo = Column(String, nullable=True)
    kyc_selfie_photo = Column(String, nullable=True)
    # Datos Pago Móvil del usuario para retiros
    pm_cedula = Column(String, nullable=True)
    pm_telefono = Column(String, nullable=True)
    pm_banco = Column(String, nullable=True)

class ChatMessage(Base):
    __tablename__ = "messages"
    id = Column(Integer, primary_key=True, index=True)
    user_email = Column(String, index=True)
    category = Column(String)  # 'recarga', 'retiro', 'soporte'
    sender = Column(String)    # 'user' o 'manager'
    text = Column(String)
    amount = Column(Float, default=0.0)
    is_resolved = Column(Boolean, default=False)
    timestamp = Column(DateTime, default=datetime.utcnow)

Base.metadata.create_all(bind=engine)

def ensure_schema():
    with engine.begin() as conn:
        cols = [row[1] for row in conn.execute(text("PRAGMA table_info(users)")).fetchall()]
        if "kyc_cedula" not in cols:
            conn.execute(text("ALTER TABLE users ADD COLUMN kyc_cedula VARCHAR"))
        conn.execute(
            text("CREATE UNIQUE INDEX IF NOT EXISTS ix_users_kyc_cedula ON users (kyc_cedula)")
        )

ensure_schema()

def init_admin():
    db = SessionLocal()
    admin_email = os.getenv("ADMIN_EMAIL")
    admin_pass = os.getenv("ADMIN_PASSWORD")
    user = db.query(User).filter(User.email == admin_email).first()
    if not user and admin_email and admin_pass:
        hashed = pwd_context.hash(admin_pass)
        admin = User(
            email=admin_email,
            hashed_password=hashed,
            is_manager=True,
            kyc_status="verified",
            balance=100.0,
        )
        db.add(admin)
        db.commit()
    db.close()
