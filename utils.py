from datetime import date, timedelta
import requests
from models import Transaction, Budget, db
from werkzeug.security import generate_password_hash, check_password_hash
from sqlalchemy import func

EXCHANGE_API = "https://api.exchangerate.host"  # free

def hash_pin(pin):
    return generate_password_hash(pin)

def check_pin_hash(pin, pin_hash):
    return check_password_hash(pin_hash, pin)

def convert_to_base(amount, from_currency, to_currency):
    if from_currency == to_currency:
        return float(amount), 1.0
    try:
        r = requests.get(f"{EXCHANGE_API}/convert", params={"from": from_currency, "to": to_currency, "amount": amount}, timeout=5)
        data = r.json()
        return float(data.get("result", amount)), float(data.get("info", {}).get("rate", 1.0))
    except Exception:
        return float(amount), 1.0  # fallback if API fails

def get_date_range_for_week(a_date=None):
    if a_date is None:
        a_date = date.today()
    start = a_date - timedelta(days=a_date.weekday())  # Monday
    end = start + timedelta(days=6)
    return start, end

def get_date_range_for_month(a_date=None):
    if a_date is None:
        a_date = date.today()
    start = a_date.replace(day=1)
    if start.month == 12:
        end = start.replace(year=start.year+1, month=1, day=1) - timedelta(days=1)
    else:
        end = start.replace(month=start.month+1, day=1) - timedelta(days=1)
    return start, end

def sum_transactions_between(start_date, end_date, base_currency):
    s = db.session.query(func.coalesce(func.sum(Transaction.base_amount), 0.0)).filter(Transaction.date >= start_date, Transaction.date <= end_date).scalar()
    return float(s or 0.0)
