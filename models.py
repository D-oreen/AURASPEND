from flask_sqlalchemy import SQLAlchemy
from datetime import datetime, date
from flask_login import UserMixin
from werkzeug.security import generate_password_hash, check_password_hash

db = SQLAlchemy()

class User(db.Model, UserMixin):
    id = db.Column(db.Integer, primary_key=True)
    email = db.Column(db.String(120), unique=True, nullable=False)
    password = db.Column(db.String(200), nullable=False)
    created_at = db.Column(db.DateTime, default=datetime.utcnow)
    
    # User settings
    base_currency = db.Column(db.String(6), default='INR')
    theme = db.Column(db.String(10), default='dark')  # 'light' or 'dark'
    pin_hash = db.Column(db.String(200), nullable=True)  # For quick access
    
    # Relationships
    expenses = db.relationship('Expense', backref='user', lazy=True, cascade='all, delete-orphan')
    categories = db.relationship('Category', backref='user', lazy=True, cascade='all, delete-orphan')
    budgets = db.relationship('Budget', backref='user', lazy=True, cascade='all, delete-orphan')
    
    def set_password(self, password):
        self.password = generate_password_hash(password)
    
    def check_password(self, password):
        return check_password_hash(self.password, password)

class Category(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    name = db.Column(db.String(50), nullable=False)
    color = db.Column(db.String(7), default='#4f46e5')  # Hex color
    icon = db.Column(db.String(10), default='📦')  # Emoji icon
    description = db.Column(db.String(200))
    order = db.Column(db.Integer, default=0)  # For sorting
    limit = db.Column(db.Float, default=0.0)  # Category spending limit (0 = no limit)
    limit_period = db.Column(db.String(10), default='monthly')  # weekly/monthly
    
    # Foreign keys
    user_id = db.Column(db.Integer, db.ForeignKey('user.id'), nullable=False)
    
    # Relationships
    expenses = db.relationship('Expense', backref='category_rel', lazy=True)
    budgets = db.relationship('Budget', backref='category', lazy=True)

class Expense(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    amount = db.Column(db.Float, nullable=False)
    currency = db.Column(db.String(6), default='INR')
    base_amount = db.Column(db.Float, nullable=False)  # Converted to base currency
    rate_used = db.Column(db.Float, default=1.0)
    description = db.Column(db.String(200))
    date = db.Column(db.Date, default=date.today, nullable=False)
    created_at = db.Column(db.DateTime, default=datetime.utcnow)
    
    # Type: expense or income
    type = db.Column(db.String(10), default='expense')  # 'expense' or 'income'
    
    # Optional fields
    payment_method = db.Column(db.String(30))  # cash, UPI, bank, card, income, other
    location = db.Column(db.String(100))
    tags = db.Column(db.String(200))  # Comma-separated tags
    is_wasteful = db.Column(db.Boolean, default=False)  # Flag for wasteful expenses
    
    # Foreign keys
    user_id = db.Column(db.Integer, db.ForeignKey('user.id'), nullable=False)
    category_id = db.Column(db.Integer, db.ForeignKey('category.id'), nullable=False)

class Budget(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    amount = db.Column(db.Float, nullable=False)
    period = db.Column(db.String(10), default='monthly')  # 'weekly' or 'monthly'
    month = db.Column(db.Integer)  # 1-12 for monthly budgets
    year = db.Column(db.Integer)
    week_number = db.Column(db.Integer)  # Week number for weekly budgets
    
    # Start and end dates for auto-reset
    start_date = db.Column(db.Date)
    end_date = db.Column(db.Date)
    
    # Foreign keys
    user_id = db.Column(db.Integer, db.ForeignKey('user.id'), nullable=False)
    category_id = db.Column(db.Integer, db.ForeignKey('category.id'), nullable=True)
    
    # If category_id is null, it's a total budget
    def __repr__(self):
        return f'<Budget {self.amount} {self.period}>'

class Verse(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    text = db.Column(db.Text, nullable=False)
    reference = db.Column(db.String(100))
    tag = db.Column(db.String(50))  # God’s provision, Stewardship, Wisdom, Contentment, Planning/budgeting
    
    # For daily rotation
    last_shown = db.Column(db.Date)
    times_shown = db.Column(db.Integer, default=0)

    context = db.Column(db.String(20))  # 'overspent', 'warning', or 'discipline'
    
    def __repr__(self):
        return f'<Verse {self.reference}>'

class Testimony(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    title = db.Column(db.String(100))
    content = db.Column(db.Text, nullable=False)
    user_id = db.Column(db.Integer, db.ForeignKey('user.id'), nullable=False)
    created_at = db.Column(db.DateTime, default=datetime.utcnow)
    is_public = db.Column(db.Boolean, default=True)
    
    # Relationships
    user = db.relationship('User', backref='testimonies')

class Challenge(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    title = db.Column(db.String(100), nullable=False)
    description = db.Column(db.Text, nullable=False)
    duration_days = db.Column(db.Integer, default=7)
    savings_target = db.Column(db.Float, default=0.0)
    category_id = db.Column(db.Integer, db.ForeignKey('category.id'), nullable=True)
    
    # Types: no_spend, save_amount, cut_category
    challenge_type = db.Column(db.String(20), default='save_amount')
    
    def __repr__(self):
        return f'<Challenge {self.title}>'