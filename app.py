from flask import Flask, render_template, request, redirect, url_for, flash, jsonify, send_file
from flask_login import LoginManager, login_user, logout_user, login_required, current_user
from werkzeug.security import generate_password_hash, check_password_hash
import csv
import io
from datetime import datetime, date
from models import db, User, Expense, Category, Budget, Verse, Testimony, Challenge
from config import Config
import sqlite3
from datetime import datetime, date, timedelta

app = Flask(__name__)
app.config.from_object(Config)
db.init_app(app)

login_manager = LoginManager()
login_manager.init_app(app)
login_manager.login_view = 'login'

@login_manager.user_loader
def load_user(user_id):
    return User.query.get(int(user_id))

# ========== HELPER FUNCTIONS ==========
def get_db_connection():
    conn = sqlite3.connect('database.db')  # adjust path if needed
    conn.row_factory = sqlite3.Row
    return conn

def init_db():
    """Create the settings table if it doesn't exist."""
    conn = get_db_connection()
    cur = conn.cursor()
    cur.execute("""
        CREATE TABLE IF NOT EXISTS settings (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            user_id INTEGER NOT NULL UNIQUE,
            base_currency TEXT NOT NULL
        )
    """)
    conn.commit()
    conn.close()

def get_user_settings(user_id):
    """Fetch user settings; insert default if missing."""
    conn = get_db_connection()
    cur = conn.cursor()

    # Check if settings exist
    cur.execute("SELECT base_currency FROM settings WHERE user_id = ?", (user_id,))
    row = cur.fetchone()

    if row:
        settings = {"base_currency": row["base_currency"]}
    else:
        # Insert default settings
        cur.execute(
            "INSERT INTO settings (user_id, base_currency) VALUES (?, ?)",
            (user_id, "USD")
        )
        conn.commit()
        settings = {"base_currency": "USD"}

    cur.close()
    conn.close()
    return settings

def create_default_aura_verses():
    """Create default AuraSpend verses in 3 contexts"""
    default_verses = [
        # Overspent verses
        ("The plans of the diligent lead to profit as surely as haste leads to poverty.", "Proverbs 21:5", "overspent"),
        ("Whoever loves pleasure will become poor; whoever loves wine and olive oil will never be rich.", "Proverbs 21:17", "overspent"),
        ("Suppose one of you wants to build a tower. Won't you first sit down and estimate the cost to see if you have enough money to complete it?", "Luke 14:28", "overspent"),
        
        # Warning verses
        ("Be sure you know the condition of your flocks, give careful attention to your herds.", "Proverbs 27:23", "warning"),
        ("Go to the ant, you sluggard; consider its ways and be wise! It has no commander, no overseer or ruler, yet it stores its provisions in summer and gathers its food at harvest.", "Proverbs 6:6-8", "warning"),
        
        # Discipline verses
        ("The wise store up choice food and olive oil, but fools gulp theirs down.", "Proverbs 21:20", "discipline"),
        ("Well done, good and faithful servant! You have been faithful with a few things; I will put you in charge of many things. Come and share your master's happiness!", "Matthew 25:21", "discipline"),
        ("Whoever can be trusted with very little can also be trusted with much.", "Luke 16:10", "discipline"),
    ]
    
    for text, reference, context in default_verses:
        if not Verse.query.filter_by(text=text).first():
            verse = Verse(
                text=text,
                reference=reference,
                context=context,  # New field you need to add
                tag=context
            )
            db.session.add(verse)
    
    db.session.commit()

# Initialize DB at app start
init_db()

def get_daily_verse():
    """Get a random verse of the day, prioritizing unseen verses"""
    today = date.today()
    
    # Try to find a verse not shown today
    verse = Verse.query.filter(Verse.last_shown != today).order_by(db.func.random()).first()
    
    # If all verses were shown today, get any random verse
    if not verse:
        verse = Verse.query.order_by(db.func.random()).first()
    
    if verse:
        verse.last_shown = today
        verse.times_shown += 1
        db.session.commit()
    
    return verse

def calculate_budget_summary(user_id):
    """Calculate weekly and monthly budget summaries"""
    today = date.today()
    current_month = today.month
    current_year = today.year
    
    # Get weekly budget
    weekly_budget = Budget.query.filter_by(
        user_id=user_id, 
        period='weekly',
        year=current_year
    ).first()
    
    # Get monthly budget
    monthly_budget = Budget.query.filter_by(
        user_id=user_id,
        period='monthly',
        month=current_month,
        year=current_year
    ).first()
    
    # Calculate weekly spending
    week_start = today  # You'll need to calculate actual week start
    weekly_spending = Expense.query.filter(
        Expense.user_id == user_id,
        Expense.date >= week_start,
        Expense.type == 'expense'
    ).with_entities(db.func.sum(Expense.base_amount)).scalar() or 0
    
    # Calculate monthly spending
    monthly_spending = Expense.query.filter(
        Expense.user_id == user_id,
        db.extract('month', Expense.date) == current_month,
        db.extract('year', Expense.date) == current_year,
        Expense.type == 'expense'
    ).with_entities(db.func.sum(Expense.base_amount)).scalar() or 0
    
    # Calculate today's spending
    today_spending = Expense.query.filter(
        Expense.user_id == user_id,
        Expense.date == today,
        Expense.type == 'expense'
    ).with_entities(db.func.sum(Expense.base_amount)).scalar() or 0
    
    # Calculate monthly income
    monthly_income = Expense.query.filter(
        Expense.user_id == user_id,
        db.extract('month', Expense.date) == current_month,
        db.extract('year', Expense.date) == current_year,
        Expense.type == 'income'
    ).with_entities(db.func.sum(Expense.base_amount)).scalar() or 0
    
    return {
        'weekly_budget': weekly_budget.amount if weekly_budget else 0,
        'weekly_spending': weekly_spending,
        'weekly_remaining': (weekly_budget.amount - weekly_spending) if weekly_budget else 0,
        'monthly_budget': monthly_budget.amount if monthly_budget else 0,
        'monthly_spending': monthly_spending,
        'monthly_remaining': (monthly_budget.amount - monthly_spending) if monthly_budget else 0,
        'today_spending': today_spending,
        'monthly_income': monthly_income,
        'net_balance': monthly_income - monthly_spending
    }

def ensure_default_categories(user_id):
    """Ensure a user has default categories. Returns True if categories were created."""
    categories = Category.query.filter_by(user_id=user_id).all()
    
    if not categories:
        default_categories = [
            {'name': 'Food & Dining', 'color': '#FF6384', 'icon': 'utensils'},
            {'name': 'Transportation', 'color': '#36A2EB', 'icon': 'car'},
            {'name': 'Shopping', 'color': '#FFCE56', 'icon': 'shopping-bag'},
            {'name': 'Entertainment', 'color': '#9966FF', 'icon': 'film'},
            {'name': 'Bills & Utilities', 'color': '#4BC0C0', 'icon': 'bolt'},
            {'name': 'Healthcare', 'color': '#FF9F40', 'icon': 'heartbeat'},
            {'name': 'Giving & Tithes', 'color': '#1a7f37', 'icon': 'hand-holding-heart'},
            {'name': 'Savings', 'color': '#28a745', 'icon': 'piggy-bank'},
            {'name': 'Education', 'color': '#17a2b8', 'icon': 'book'},
            {'name': 'Other', 'color': '#6c757d', 'icon': 'ellipsis-h'}
        ]
        
        for cat_data in default_categories:
            category = Category(
                name=cat_data['name'],
                color=cat_data['color'],
                icon=cat_data['icon'],
                user_id=user_id
            )
            db.session.add(category)
        
        db.session.commit()
        return True
    
    return False

# ========== AURASPEND HELPERS ==========
def calculate_aura_limits(user_id, total_budget, start_date, end_date):
    """AuraSpend's core recalculation logic"""
    from datetime import date
    
    today = date.today()
    total_spent = Expense.query.filter_by(
        user_id=user_id, 
        type='expense'
    ).with_entities(db.func.sum(Expense.base_amount)).scalar() or 0
    
    remaining_balance = total_budget - total_spent
    remaining_days = max(1, (end_date - today).days)  # Prevent division by zero
    
    # Core AuraSpend formula
    new_daily_limit = remaining_balance / remaining_days
    new_monthly_limit = new_daily_limit * 30
    
    return {
        'remaining_balance': remaining_balance,
        'total_spent': total_spent,
        'remaining_days': remaining_days,
        'daily_limit': new_daily_limit,
        'monthly_limit': new_monthly_limit,
        'total_budget': total_budget,
        'start_date': start_date,
        'end_date': end_date
    }

def get_aura_verse(spent_today, daily_limit, remaining_balance, remaining_days):
    """Get context-specific verse for AuraSpend"""
    import random
    
    # 🔴 OVERSHOT verses
    overspent_verses = [
        {"reference": "Proverbs 21:5", "text": "The plans of the diligent lead to profit as surely as haste leads to poverty."},
        {"reference": "Proverbs 21:17", "text": "Whoever loves pleasure will become poor; whoever loves wine and olive oil will never be rich."},
        {"reference": "Luke 14:28", "text": "Suppose one of you wants to build a tower. Won't you first sit down and estimate the cost..."}
    ]
    
    # 🟡 WARNING verses
    warning_verses = [
        {"reference": "Proverbs 27:23", "text": "Be sure you know the condition of your flocks, give careful attention to your herds."},
        {"reference": "Luke 14:28", "text": "Suppose one of you wants to build a tower. Won't you first sit down and estimate the cost..."}
    ]
    
    # 🟢 DISCIPLINE verses
    discipline_verses = [
        {"reference": "Proverbs 21:20", "text": "The wise store up choice food and olive oil, but fools gulp theirs down."},
        {"reference": "Matthew 25:21", "text": "Well done, good and faithful servant! You have been faithful with a few things; I will put you in charge of many things."}
    ]
    
    # Determine context
    if spent_today > daily_limit or remaining_balance < 0:
        pool = overspent_verses
    elif remaining_days > 0 and (remaining_balance / remaining_days) < daily_limit:
        pool = warning_verses
    else:
        pool = discipline_verses
    
    return random.choice(pool)

def get_extra_money_suggestions(remaining_balance, daily_limit):
    """Gently suggest extra money options when buffer is low"""
    if remaining_balance < (daily_limit * 7):  # Less than 1 week buffer
        return [
            "Consider a small side job this week",
            "Review subscriptions you can pause",
            "Sell unused items online",
            "Offer your skills on freelance platforms"
        ]
    return []

# ========== BASIC PAGES ==========

@app.route('/')
def landing():
    # Get a random verse from the database
    verse = Verse.query.order_by(db.func.random()).first()
    
    # If no verses in database, create some defaults
    if not verse:
        # Add default verses to database
        default_verses = [
            {'text': 'For where your treasure is, there your heart will be also.', 
             'reference': 'Matthew 6:21', 
             'tag': 'stewardship'},
            {'text': 'Honor the LORD with your wealth, with the firstfruits of all your crops.', 
             'reference': 'Proverbs 3:9', 
             'tag': 'provision'},
            {'text': 'The earth is the LORD\'s, and everything in it, the world, and all who live in it.', 
             'reference': 'Psalm 24:1', 
             'tag': 'stewardship'},
            {'text': 'Whoever can be trusted with very little can also be trusted with much.', 
             'reference': 'Luke 16:10', 
             'tag': 'wisdom'},
            {'text': 'Keep your lives free from the love of money and be content with what you have.', 
             'reference': 'Hebrews 13:5', 
             'tag': 'contentment'},
        ]
        
        for verse_data in default_verses:
            new_verse = Verse(
                text=verse_data['text'],
                reference=verse_data['reference'],
                tag=verse_data['tag']
            )
            db.session.add(new_verse)
        
        db.session.commit()
        
        # Now get a random verse
        verse = Verse.query.order_by(db.func.random()).first()
    
    # Update the verse's last_shown and times_shown
    verse.last_shown = date.today()
    verse.times_shown = (verse.times_shown or 0) + 1
    db.session.commit()
    
    return render_template('landing.html', verse=verse)

@app.route('/')
def index():
    if current_user.is_authenticated:
        return redirect(url_for('dashboard'))  # This should point to your dashboard route
    else:
        # For non-logged-in users, show a simple landing page
        verse = get_daily_verse()
        return render_template('landing.html', verse=verse)  # Create this simple page
    
@app.route('/auraspend_setup', methods=['GET', 'POST'])
@login_required
def auraspend_setup():
    """Simple AuraSpend budget setup"""
    if request.method == 'POST':
        try:
            total_budget = float(request.form.get('total_budget', 0))
            duration_days = int(request.form.get('duration_days', 30))
            
            if total_budget <= 0:
                flash('Please enter a valid budget amount greater than 0.', 'error')
                return redirect(url_for('auraspend_setup'))
            
            if duration_days <= 0 or duration_days > 365:
                flash('Please enter a duration between 1 and 365 days.', 'error')
                return redirect(url_for('auraspend_setup'))
            
            start_date = date.today()
            end_date = start_date + timedelta(days=duration_days)
            
            # Store as AuraSpend budget
            budget = Budget.query.filter_by(
                user_id=current_user.id,
                period='auraspend'
            ).first()
            
            if not budget:
                budget = Budget(
                    amount=total_budget,
                    period='auraspend',
                    month=start_date.month,
                    year=start_date.year,
                    user_id=current_user.id,
                    start_date=start_date,
                    end_date=end_date
                )
                db.session.add(budget)
                message = 'AuraSpend budget set up successfully!'
            else:
                budget.amount = total_budget
                budget.start_date = start_date
                budget.end_date = end_date
                message = 'AuraSpend budget updated successfully!'
            
            db.session.commit()
            flash(message, 'success')
            return redirect(url_for('auraspend_dashboard'))
            
        except ValueError:
            flash('Please enter valid numbers for budget and duration.', 'error')
            return redirect(url_for('auraspend_setup'))
    
    return render_template('auraspend_setup.html')

@app.route('/auraspend_dashboard')
@login_required
def auraspend_dashboard():
    """AuraSpend-specific dashboard with context-aware verses"""
    from datetime import date
    
    # Get AuraSpend budget (using your existing Budget model)
    budget = Budget.query.filter_by(
        user_id=current_user.id,
        period='auraspend'
    ).first()
    
    if not budget:
        return redirect(url_for('auraspend_setup'))
    
    # Calculate AuraSpend limits
    aura_data = calculate_aura_limits(
        current_user.id,
        budget.amount,
        budget.start_date,
        budget.end_date
    )
    
    # Calculate today's spending
    today = date.today()
    spent_today = Expense.query.filter_by(
        user_id=current_user.id,
        type='expense',
        date=today
    ).with_entities(db.func.sum(Expense.base_amount)).scalar() or 0
    
    # Get context-aware verse
    verse_data = get_aura_verse(
        spent_today,
        aura_data['daily_limit'],
        aura_data['remaining_balance'],
        aura_data['remaining_days']
    )
    
    # Determine status and message
    if spent_today > aura_data['daily_limit']:
        verse_status = "Overspent"
        verse_context_message = "Wisdom for course correction"
    elif aura_data['remaining_balance'] / max(1, aura_data['remaining_days']) < aura_data['daily_limit']:
        verse_status = "Warning"
        verse_context_message = "Caution and planning advised"
    else:
        verse_status = "Discipline"
        verse_context_message = "Encouragement for faithfulness"
    
    # Get gentle suggestions if buffer is low
    suggestions = get_extra_money_suggestions(
        aura_data['remaining_balance'],
        aura_data['daily_limit']
    )
    
    # Calculate buffer days
    buffer_days = aura_data['remaining_balance'] / aura_data['daily_limit'] if aura_data['daily_limit'] > 0 else 0
    
    # Get recent expenses
    recent_expenses = Expense.query.filter_by(
        user_id=current_user.id,
        type='expense'
    ).filter(
        Expense.date >= budget.start_date,
        Expense.date <= budget.end_date
    ).order_by(Expense.date.desc()).limit(10).all()
    
    # Format for template
    recent_txs = []
    for exp in recent_expenses:
        category = Category.query.get(exp.category_id)
        recent_txs.append({
            'id': exp.id,
            'date': exp.date,
            'base_amount': exp.base_amount,
            'raw_amount': exp.amount,
            'currency': exp.currency,
            'category': category.name if category else 'Uncategorized',
            'payment_method': exp.payment_method,
            'notes': exp.description
        })
    
    return render_template('auraspend_dashboard.html',
        aura_data=aura_data,
        spent_today=spent_today,
        verse=verse_data,
        verse_status=verse_status,
        verse_context_message=verse_context_message,
        suggestions=suggestions,
        buffer_days=buffer_days,
        daily_avg_remaining=aura_data['remaining_balance'] / max(1, aura_data['remaining_days']),
        recent_txs=recent_txs,
        today_date=today.strftime('%B %d, %Y')
    )

@app.route('/dashboard')
@login_required
def dashboard():
    # Get budget summary
    budget_summary = calculate_budget_summary(current_user.id)
    
    # Get recent expenses
    recent_expenses = Expense.query.filter_by(user_id=current_user.id)\
        .order_by(Expense.date.desc()).limit(10).all()
    
    # Get category breakdown for chart
    categories = Category.query.filter_by(user_id=current_user.id).all()
    category_data = []
    
    for category in categories:
        spending = Expense.query.filter_by(
            category_id=category.id, 
            user_id=current_user.id,
            type='expense'
        ).with_entities(db.func.sum(Expense.base_amount)).scalar() or 0
        
        if spending > 0:
            category_data.append({
                'name': category.name,
                'amount': spending,
                'color': category.color,
                'limit': category.limit,
                'limit_period': category.limit_period
            })
    
    # Get daily verse
    verse = get_daily_verse()
    
    # Get motivational messages based on spending
    messages = []
    if budget_summary['monthly_remaining'] > 0:
        messages.append("You're doing well this month! Keep it up!")
    elif budget_summary['weekly_spending'] < budget_summary['weekly_budget'] * 0.5:
        messages.append("Great discipline this week! God honors faithfulness.")
    else:
        messages.append("Every small saving matters. God will provide!")
    
    # Check for wasteful expenses
    wasteful_categories = []
    for category in categories:
        if category.limit > 0:
            spending = Expense.query.filter_by(
                category_id=category.id,
                user_id=current_user.id,
                type='expense'
            ).with_entities(db.func.sum(Expense.base_amount)).scalar() or 0
            
            if spending > category.limit * 0.8:  # 80% of limit
                wasteful_categories.append({
                    'name': category.name,
                    'spending': spending,
                    'limit': category.limit
                })

    current_weekday = datetime.now().weekday()  # Monday=0, Sunday=6
    settings = get_user_settings(current_user.id)            
    
    return render_template('dashboard.html',
                         budget_summary=budget_summary,
                         recent_expenses=recent_expenses,
                         categories=category_data,
                         verse=verse,
                         messages=messages,
                         wasteful_categories=wasteful_categories,
                         settings=settings,
                         current_weekday=current_weekday)

@app.route('/history')
def history():
    return render_template('history.html')

@app.route('/help')
def help_page():
    return render_template('help.html')

@app.route('/privacy')
def privacy():
    return render_template('privacy.html')

@app.route('/terms')
def terms():
    return render_template('terms.html')

@app.route('/contact', methods=['GET', 'POST'])
def contact():
    if request.method == 'POST':
        name = request.form.get('name')
        email = request.form.get('email')
        subject = request.form.get('subject')
        message = request.form.get('message')
        
        flash('Thank you for your message! We will get back to you soon.', 'success')
        return redirect(url_for('contact'))
    
    return render_template('contact.html')

# ========== AUTHENTICATION ==========

@app.route('/login', methods=['GET', 'POST'])
def login():
    if current_user.is_authenticated:
        return redirect(url_for('dashboard'))
    
    if request.method == 'POST':
        email = request.form.get('email')
        password = request.form.get('password')
        user = User.query.filter_by(email=email).first()
        
        if user and user.check_password(password):
            login_user(user)
            flash('Logged in successfully!', 'success')
            return redirect(url_for('dashboard'))
        else:
            flash('Invalid email or password', 'error')
    
    return render_template('login.html')

@app.route('/register', methods=['GET', 'POST'])
def register():
    if current_user.is_authenticated:
        return redirect(url_for('dashboard'))
    
    if request.method == 'POST':
        email = request.form.get('email')
        password = request.form.get('password')
        confirm_password = request.form.get('confirm_password')
        
        if password != confirm_password:
            flash('Passwords do not match', 'error')
            return redirect(url_for('register'))
        
        if User.query.filter_by(email=email).first():
            flash('Email already registered', 'error')
            return redirect(url_for('register'))
        
        new_user = User(email=email)
        new_user.set_password(password)
        
        db.session.add(new_user)
        db.session.commit()
        
        flash('Registration successful! Please login.', 'success')
        return redirect(url_for('login'))
    
    return render_template('register.html')

@app.route('/forgot_password', methods=['GET', 'POST'])
def forgot_password():
    if request.method == 'POST':
        email = request.form.get('email')

        # No real feature yet — just acknowledge
        flash("Password reset feature is not implemented yet.", "info")

        return redirect(url_for('login'))

    return render_template('forgot_password.html')

@app.route('/logout')
@login_required
def logout():
    logout_user()
    flash('Logged out successfully', 'success')
    return redirect(url_for('index'))

# ========== EXPENSE MANAGEMENT ==========

@app.route('/expenses')
@login_required
def expenses():
    page = request.args.get('page', 1, type=int)
    per_page = 20
    
    # Get filter parameters
    category_filter = request.args.get('category', 'all')
    payment_filter = request.args.get('payment', 'all')
    type_filter = request.args.get('type', 'all')
    
    # FIRST: Ensure user has categories
    categories = Category.query.filter_by(user_id=current_user.id).all()
    
    # If no categories, create default ones
    if not categories:
        default_categories = [
            ("Food & Dining", "#FF6384", "utensils"),
            ("Transportation", "#36A2EB", "car"),
            ("Shopping", "#FFCE56", "shopping-bag"),
            ("Entertainment", "#9966FF", "film"),
            ("Bills & Utilities", "#4BC0C0", "bolt"),
            ("Healthcare", "#FF9F40", "heartbeat"),
            ("Giving", "#1a7f37", "hand-holding-heart"),
            ("Savings", "#28a745", "piggy-bank"),
            ("Education", "#17a2b8", "book"),
            ("Other", "#6c757d", "ellipsis-h")
        ]
        
        for name, color, icon in default_categories:
            cat = Category(name=name, color=color, icon=icon, user_id=current_user.id)
            db.session.add(cat)
        
        db.session.commit()
        categories = Category.query.filter_by(user_id=current_user.id).all()
        flash('Default categories have been created for your account.', 'info')
    
    # Build query
    query = Expense.query.filter_by(user_id=current_user.id)
    
    if category_filter != 'all':
        query = query.filter_by(category_id=category_filter)
    
    if payment_filter != 'all':
        query = query.filter_by(payment_method=payment_filter)
    
    if type_filter != 'all':
        query = query.filter_by(type=type_filter)
    
    expenses_list = query.order_by(Expense.date.desc())\
        .paginate(page=page, per_page=per_page)
    
    # Get all payment methods for filter dropdown
    payment_methods = db.session.query(Expense.payment_method)\
        .filter_by(user_id=current_user.id)\
        .distinct().all()
    payment_methods = [pm[0] for pm in payment_methods if pm[0]]
    
    # Get all expense types for filter dropdown
    expense_types = db.session.query(Expense.type)\
        .filter_by(user_id=current_user.id)\
        .distinct().all()
    expense_types = [et[0] for et in expense_types if et[0]]
    
    # Calculate summary statistics
    today = date.today()
    week_start = today - timedelta(days=today.weekday())
    month_start = date(today.year, today.month, 1)
    
    # Weekly stats - FIXED: Using 'weekly_spent' instead of 'weekly_expenses'
    weekly_spent = Expense.query.filter(
        Expense.user_id == current_user.id,
        Expense.date >= week_start,
        Expense.type == 'expense'
    ).with_entities(db.func.sum(Expense.base_amount)).scalar() or 0
    
    # Monthly stats - FIXED: Using 'monthly_spent' instead of 'monthly_expenses'
    monthly_spent = Expense.query.filter(
        Expense.user_id == current_user.id,
        Expense.date >= month_start,
        Expense.type == 'expense'
    ).with_entities(db.func.sum(Expense.base_amount)).scalar() or 0
    
    # Today's expenses - FIXED: Renamed to 'today_spent' to match template
    today_spent = Expense.query.filter(
        Expense.user_id == current_user.id,
        Expense.date == today,
        Expense.type == 'expense'
    ).with_entities(db.func.sum(Expense.base_amount)).scalar() or 0
    
    # Monthly income
    monthly_income = Expense.query.filter(
        Expense.user_id == current_user.id,
        Expense.date >= month_start,
        Expense.type == 'income'
    ).with_entities(db.func.sum(Expense.base_amount)).scalar() or 0
    
    # Category breakdown for chart
    category_breakdown = db.session.query(
        Category.name,
        db.func.sum(Expense.base_amount).label('total')
    ).join(Expense, Expense.category_id == Category.id)\
     .filter(Expense.user_id == current_user.id)\
     .filter(Expense.type == 'expense')\
     .filter(Expense.date >= month_start)\
     .group_by(Category.name).all()
    
    # Convert to dictionary for template
    category_data = {
        'labels': [cat[0] for cat in category_breakdown],
        'amounts': [float(cat[1]) for cat in category_breakdown]
    }
    
    # Get recent transactions (last 10)
    recent_transactions = Expense.query\
        .filter_by(user_id=current_user.id)\
        .order_by(Expense.date.desc())\
        .limit(10).all()
    
    # Format for template
    formatted_recent = []
    for exp in recent_transactions:
        category = Category.query.get(exp.category_id)
        formatted_recent.append({
            'id': exp.id,
            'date': exp.date,
            'description': exp.description,
            'category': category.name if category else 'Unknown',
            'category_icon': category.icon if category else 'tag',
            'amount': exp.base_amount,
            'currency': exp.currency,
            'type': exp.type,
            'payment_method': exp.payment_method,
            'converted_amount': exp.base_amount  # Already in base currency
        })
    
    # Get user's budget settings if they exist
    weekly_budget = getattr(current_user, 'weekly_budget', 5000) or 5000
    monthly_budget = getattr(current_user, 'monthly_budget', 20000) or 20000
    
    return render_template('expenses.html',
                         expenses=expenses_list,
                         categories=categories,
                         payment_methods=payment_methods,
                         expense_types=expense_types,
                         recent_transactions=formatted_recent,
                         current_filters={
                             'category': category_filter,
                             'payment': payment_filter,
                             'type': type_filter
                         },
                         # FIXED: Using correct key names that match the template
                         summary={
                             'weekly_spent': float(weekly_spent),  # Changed from 'weekly_expenses'
                             'monthly_spent': float(monthly_spent),  # Changed from 'monthly_expenses'
                             'today_spent': float(today_spent),  # Changed from 'today_expenses'
                             'monthly_income': float(monthly_income),
                             'net_balance': float(monthly_income - monthly_spent),
                             'weekly_budget': float(weekly_budget),
                             'monthly_budget': float(monthly_budget)
                         },
                         category_data=category_data)

@app.route('/add_expense', methods=['GET', 'POST'])
@login_required
def add_expense():
    from datetime import date
    
    # Fetch user's categories
    categories = Category.query.filter_by(user_id=current_user.id).all()

    # Auto-create default categories if none exist
    if not categories:
        default_categories = [
            {'name': 'Food', 'color': '#f87171', 'icon': '🍔'},
            {'name': 'Transport', 'color': '#34d399', 'icon': '🚌'},
            {'name': 'Shopping', 'color': '#60a5fa', 'icon': '🛍️'},
            {'name': 'Bills', 'color': '#facc15', 'icon': '💡'},
            {'name': 'Entertainment', 'color': '#a78bfa', 'icon': '🎮'},
            {'name': 'Income', 'color': '#22c55e', 'icon': '💰'},
            {'name': 'Other', 'color': '#f472b6', 'icon': '📦'},
        ]
        for cat in default_categories:
            new_cat = Category(
                name=cat['name'],
                color=cat['color'],
                icon=cat['icon'],
                user_id=current_user.id
            )
            db.session.add(new_cat)
        db.session.commit()

        # Refresh categories after creation
        categories = Category.query.filter_by(user_id=current_user.id).all()

    # Fetch user settings
    settings = get_user_settings(current_user.id)
    
    # ========== AURASPEND DATA ==========
    # Check if user has AuraSpend budget
    aura_budget = Budget.query.filter_by(
        user_id=current_user.id,
        period='auraspend'
    ).first()
    
    aura_data = None
    spent_today = 0
    has_aura_budget = False
    
    if aura_budget:
        has_aura_budget = True
        # Calculate AuraSpend limits
        aura_data = calculate_aura_limits(
            current_user.id,
            aura_budget.amount,
            aura_budget.start_date,
            aura_budget.end_date
        )
        
        # Calculate today's spending
        today = date.today()
        spent_today = Expense.query.filter_by(
            user_id=current_user.id,
            type='expense',
            date=today
        ).with_entities(db.func.sum(Expense.base_amount)).scalar() or 0
    # ========== END AURASPEND DATA ==========

    if request.method == 'POST':
        try:
            # Get form data
            amount = float(request.form.get('amount', 0))
            currency = request.form.get('currency', settings.get('base_currency', 'INR'))
            category_id = request.form.get('category_id')
            expense_type = request.form.get('type', 'expense')
            date_str = request.form.get('date')
            
            # Validate amount
            if amount <= 0:
                flash('Please enter a valid amount greater than 0', 'danger')
                return redirect(url_for('add_expense'))
            
            # Validate category for expenses
            if expense_type == 'expense' and (not category_id or category_id == ''):
                flash('Please select a category for this expense', 'danger')
                return redirect(url_for('add_expense'))
            
            # Convert category_id to integer if provided
            if category_id:
                category_id = int(category_id)
            
            # Verify category exists and belongs to user
            if category_id:
                category = Category.query.filter_by(id=category_id, user_id=current_user.id).first()
                if not category:
                    flash('Invalid category selected', 'danger')
                    return redirect(url_for('add_expense'))
            
            # Handle date
            try:
                date_obj = datetime.strptime(date_str, '%Y-%m-%d').date() if date_str else date.today()
            except ValueError:
                date_obj = date.today()
            
            # Get other form data
            description = request.form.get('note', '').strip()  # Changed from 'description' to 'note'
            payment_method = request.form.get('payment_method', 'cash')
            
            # Calculate base amount (convert to base currency if needed)
            base_amount = amount
            rate_used = 1.0
            
            if currency != settings.get('base_currency', 'INR'):
                # Get exchange rate (you should have a CurrencyRate model)
                # For now, use hardcoded rates
                exchange_rates = {
                    'USD': 83.5,
                    'EUR': 89.2,
                    'GBP': 105.8,
                    'AED': 22.7
                }
                rate_used = exchange_rates.get(currency, 1.0)
                base_amount = amount * rate_used
            
            # Check if this might be wasteful
            is_wasteful = False
            wasteful_message = None
            
            if expense_type == 'expense' and category_id:
                category = Category.query.get(category_id)
                if category and category.limit and category.limit > 0:
                    month_start = date_obj.replace(day=1)
                    monthly_spending = Expense.query.filter(
                        Expense.category_id == category_id,
                        Expense.user_id == current_user.id,
                        Expense.date >= month_start,
                        Expense.type == 'expense'
                    ).with_entities(db.func.sum(Expense.base_amount)).scalar() or 0

                    if monthly_spending + base_amount > category.limit * 0.8:
                        is_wasteful = True
                        wasteful_message = f'Note: You\'re approaching your {category.name} limit!'
            
            # ========== AURASPEND CHECK ==========
            # Check if this expense causes overspending
            aura_overspent = False
            aura_message = None
            verse_context = None
            
            if has_aura_budget and expense_type == 'expense':
                today = date.today()
                if date_obj == today:  # Only check for today's expenses
                    if spent_today + base_amount > aura_data['daily_limit']:
                        aura_overspent = True
                        overspent_by = (spent_today + base_amount) - aura_data['daily_limit']
                        aura_message = f'AuraSpend: This puts you {overspent_by:.2f} over your daily limit.'
                        
                        # Determine verse context
                        if spent_today + base_amount > aura_data['daily_limit']:
                            verse_context = 'overspent'
                        elif (aura_data['remaining_balance'] - base_amount) / max(1, aura_data['remaining_days']) < aura_data['daily_limit']:
                            verse_context = 'warning'
                        else:
                            verse_context = 'discipline'
            # ========== END AURASPEND CHECK ==========
            
            # Create the expense
            new_expense = Expense(
                amount=amount,
                currency=currency,
                base_amount=base_amount,
                rate_used=rate_used,
                category_id=category_id,
                type=expense_type,
                date=date_obj,
                description=description,
                payment_method=payment_method,
                is_wasteful=is_wasteful,
                user_id=current_user.id
            )

            db.session.add(new_expense)
            db.session.commit()

            # ========== AURASPEND AUTO-RECALC & FLASH MESSAGES ==========
            if has_aura_budget and expense_type == 'expense':
                # Get context-specific verse
                verse = get_aura_verse(
                    spent_today + base_amount if date_obj == date.today() else spent_today,
                    aura_data['daily_limit'],
                    aura_data['remaining_balance'] - base_amount,
                    aura_data['remaining_days']
                )
                
                if aura_overspent:
                    flash(f'{aura_message} Daily limit recalculated.', 'warning')
                    flash(f'📖 {verse["reference"]}: {verse["text"]}', 'info')
                else:
                    flash('Expense added. AuraSpend daily limit recalculated.', 'info')
                    if verse_context == 'discipline':
                        flash(f'📖 {verse["reference"]}: {verse["text"]}', 'success')
                    elif verse_context == 'warning':
                        flash(f'📖 {verse["reference"]}: {verse["text"]}', 'warning')
            elif wasteful_message:
                flash(f'Expense added. {wasteful_message}', 'warning')
            else:
                flash('Expense added successfully!', 'success')

            return redirect(url_for('expenses'))
            
        except ValueError as e:
            db.session.rollback()
            flash(f'Invalid input: {str(e)}', 'danger')
            return redirect(url_for('add_expense'))
        except Exception as e:
            db.session.rollback()
            flash(f'Error adding expense: {str(e)}', 'danger')
            return redirect(url_for('add_expense'))

    # GET request - render form
    today = date.today()
    
    return render_template('add_expense.html', 
                         categories=categories, 
                         settings=settings,
                         today=today.strftime('%Y-%m-%d'),
                         # AuraSpend data
                         aura_data=aura_data,
                         spent_today=spent_today,
                         has_aura_budget=has_aura_budget)

@app.route('/add_income', methods=['GET', 'POST'])
@login_required
def add_income():
    from datetime import date
    from models import Category, Expense, Budget
    
    # ========== GET REQUEST ==========
    if request.method == 'GET':
        # Get or create Income category
        income_category = Category.query.filter_by(
            name='Income', 
            user_id=current_user.id
        ).first()
        
        if not income_category:
            income_category = Category(
                name='Income',
                color='#10b981',
                icon='💰',
                user_id=current_user.id
            )
            db.session.add(income_category)
            db.session.commit()
        
        # Calculate monthly income statistics for sidebar
        today = date.today()
        month_start = date(today.year, today.month, 1)
        
        # Get all income for current month
        monthly_income_data = Expense.query.filter(
            Expense.user_id == current_user.id,
            Expense.type == 'income',
            Expense.date >= month_start
        ).all()
        
        # Calculate totals by category
        monthly_income = {
            'total': sum(exp.base_amount for exp in monthly_income_data),
            'salary': sum(exp.base_amount for exp in monthly_income_data if 'salary' in exp.description.lower()),
            'gifts': sum(exp.base_amount for exp in monthly_income_data if any(word in exp.description.lower() for word in ['gift', 'donation', 'present'])),
            'investments': sum(exp.base_amount for exp in monthly_income_data if any(word in exp.description.lower() for word in ['dividend', 'interest', 'investment', 'return'])),
            'other': sum(exp.base_amount for exp in monthly_income_data if not any(word in exp.description.lower() for word in ['salary', 'gift', 'donation', 'dividend', 'interest']))
        }
        
        # Add progress data
        monthly_income['days_passed'] = today.day
        monthly_income['total_days'] = 30  # approximate
        monthly_income['progress'] = min(100, (today.day / 30) * 100)
        
        # Get recent income transactions
        recent_income = Expense.query.filter_by(
            user_id=current_user.id,
            type='income'
        ).order_by(Expense.date.desc()).limit(5).all()
        
        # Check if user has AuraSpend budget
        has_aura_budget = Budget.query.filter_by(
            user_id=current_user.id,
            period='auraspend'
        ).first() is not None
        
        return render_template('add_income.html',
                             monthly_income=monthly_income,
                             recent_income=recent_income,
                             today=today.strftime('%Y-%m-%d'),
                             has_aura_budget=has_aura_budget)
    
    # ========== POST REQUEST ==========
    elif request.method == 'POST':
        try:
            # Get form data from your HTML form
            amount = float(request.form.get('amount', 0))
            currency = request.form.get('currency', current_user.base_currency)
            source = request.form.get('source', 'Unknown Source')
            income_category_name = request.form.get('category', 'salary')
            payment_method = request.form.get('payment_method', 'bank_transfer')
            date_str = request.form.get('date')
            description = request.form.get('description', '')
            
            # Validate amount
            if amount <= 0:
                flash('Please enter a valid amount greater than 0', 'danger')
                return redirect(url_for('add_income'))
            
            # Handle date
            try:
                date_obj = datetime.strptime(date_str, '%Y-%m-%d').date() if date_str else date.today()
            except ValueError:
                date_obj = date.today()
            
            # Get or create Income category
            income_category = Category.query.filter_by(
                name='Income', 
                user_id=current_user.id
            ).first()
            
            if not income_category:
                income_category = Category(
                    name='Income',
                    color='#10b981',
                    icon='💰',
                    user_id=current_user.id
                )
                db.session.add(income_category)
                db.session.commit()
            
            # Calculate base amount (convert to base currency if needed)
            base_amount = amount
            rate_used = 1.0
            
            if currency != current_user.base_currency:
                # Get exchange rate
                exchange_rates = {
                    'USD': 83.5,
                    'EUR': 89.2,
                    'GBP': 105.8,
                    'AED': 22.7
                }
                rate_used = exchange_rates.get(currency, 1.0)
                base_amount = amount * rate_used
            
            # Get stewardship percentages
            tithe_percentage = float(request.form.get('tithe_percentage', 10))
            savings_percentage = float(request.form.get('savings_percentage', 20))
            
            # Calculate stewardship amounts
            tithe_amount = (base_amount * tithe_percentage / 100)
            savings_amount = (base_amount * savings_percentage / 100)
            
            # Build description with stewardship info
            full_description = f"{source}"
            if description:
                full_description += f" - {description}"
            
            full_description += f" | Tithe: {tithe_percentage}%, Savings: {savings_percentage}%"
            
            # Create the income record
            new_income = Expense(
                amount=amount,
                currency=currency,
                base_amount=base_amount,
                rate_used=rate_used,
                category_id=income_category.id,
                type='income',
                date=date_obj,
                description=full_description,
                payment_method=payment_method,
                user_id=current_user.id,
                metadata={
                    'source': source,
                    'category': income_category_name,
                    'tithe_percentage': tithe_percentage,
                    'savings_percentage': savings_percentage,
                    'tithe_amount': tithe_amount,
                    'savings_amount': savings_amount
                }
            )
            
            db.session.add(new_income)
            db.session.commit()
            
            # ========== AURASPEND INTEGRATION ==========
            # If user has AuraSpend budget, income increases their total budget
            aura_budget = Budget.query.filter_by(
                user_id=current_user.id,
                period='auraspend'
            ).first()
            
            if aura_budget:
                # Update AuraSpend budget with the new income
                aura_budget.amount += base_amount
                db.session.commit()
                
                # Calculate new limits
                from utils import calculate_aura_limits
                aura_data = calculate_aura_limits(
                    current_user.id,
                    aura_budget.amount,
                    aura_budget.start_date,
                    aura_budget.end_date
                )
                
                # Show AuraSpend-specific feedback
                flash(f'💰 Income of {base_amount:.2f} {current_user.base_currency} added successfully!', 'success')
                flash(f'⚡ AuraSpend: Budget increased to {aura_budget.amount:.2f} {current_user.base_currency}', 'info')
                flash(f'📊 New daily limit: {aura_data["daily_limit"]:.2f} {current_user.base_currency}', 'info')
                
                # Show stewardship encouragement
                if tithe_percentage >= 10:
                    flash(f'🙏 Thank you for tithing {tithe_percentage}%! "Honor the LORD with your wealth" (Proverbs 3:9)', 'success')
                else:
                    flash(f'💡 Consider increasing your giving. The biblical standard is 10%.', 'warning')
                    
            else:
                # Regular feedback for non-AuraSpend users
                flash(f'Income of {base_amount:.2f} {current_user.base_currency} added successfully!', 'success')
                if tithe_percentage >= 10:
                    flash(f'Thank you for faithful stewardship! {tithe_percentage}% given back to God.', 'success')
            
            return redirect(url_for('expenses'))
            
        except ValueError as e:
            db.session.rollback()
            flash(f'Invalid input: {str(e)}', 'danger')
            return redirect(url_for('add_income'))
        except Exception as e:
            db.session.rollback()
            flash(f'Error adding income: {str(e)}', 'danger')
            return redirect(url_for('add_income'))

@app.route('/edit_expense/<int:expense_id>', methods=['GET', 'POST'])
@login_required
def edit_expense(expense_id):
    expense = Expense.query.get_or_404(expense_id)
    
    if expense.user_id != current_user.id:
        flash('Unauthorized access', 'error')
        return redirect(url_for('expenses'))
    
    categories = Category.query.filter_by(user_id=current_user.id).all()
    
    if request.method == 'POST':
        expense.amount = float(request.form.get('amount', 0))
        expense.currency = request.form.get('currency', current_user.base_currency)
        expense.base_amount = float(request.form.get('base_amount', expense.amount))
        expense.category_id = request.form.get('category_id')
        expense.type = request.form.get('type', 'expense')
        expense.description = request.form.get('description', '')
        expense.payment_method = request.form.get('payment_method', 'cash')
        
        date_str = request.form.get('date')
        if date_str:
            try:
                expense.date = datetime.strptime(date_str, '%Y-%m-%d').date()
            except:
                pass
        
        db.session.commit()
        flash('Expense updated successfully!', 'success')
        return redirect(url_for('expenses'))
    
    return render_template('edit_expense.html',
                         expense=expense,
                         categories=categories)

@app.route('/delete_expense/<int:expense_id>', methods=['GET', 'POST'])
@login_required
def delete_expense(expense_id):
    expense = Expense.query.get_or_404(expense_id)
    
    if expense.user_id != current_user.id:
        flash('Unauthorized access', 'error')
        return redirect(url_for('expenses'))
    
    if request.method == 'POST':
        db.session.delete(expense)
        db.session.commit()
        flash('Expense deleted successfully!', 'success')
        return redirect(url_for('expenses'))
    
    return render_template('delete_expense.html', expense=expense)

# ========== CATEGORY MANAGEMENT ==========

@app.route('/manage_categories')
@login_required
def manage_categories():
    categories = Category.query.filter_by(user_id=current_user.id)\
        .order_by(Category.order, Category.name).all()
    
    # Get transaction counts and amounts for each category
    for category in categories:
        expenses_query = Expense.query.filter_by(
            category_id=category.id, 
            user_id=current_user.id
        )
        
        category.transaction_count = expenses_query.count()
        category.total_amount = expenses_query.with_entities(
            db.func.sum(Expense.base_amount)
        ).scalar() or 0
        
        # Calculate limit usage
        if category.limit > 0:
            category.limit_usage = (category.total_amount / category.limit) * 100
        else:
            category.limit_usage = 0
    
    total_transactions = Expense.query.filter_by(user_id=current_user.id).count()
    
    # Find most used category
    most_used = max(categories, key=lambda c: c.transaction_count) if categories else None
    
    # Find highest spending category
    highest_spending = max(categories, key=lambda c: c.total_amount) if categories else None
    
    return render_template('manage_categories.html',
                         categories=categories,
                         total_transactions=total_transactions,
                         most_used_category=most_used,
                         highest_spending_category=highest_spending,
                         last_updated=datetime.now().strftime('%Y-%m-%d'))

@app.route('/add_category', methods=['GET', 'POST'])
@login_required
def add_category():
    if request.method == 'POST':
        name = request.form.get('name')
        color = request.form.get('color', '#4f46e5')
        icon = request.form.get('icon', '📦')
        description = request.form.get('description', '')
        limit = float(request.form.get('limit', 0))
        limit_period = request.form.get('limit_period', 'monthly')
        
        existing = Category.query.filter_by(
            name=name, user_id=current_user.id
        ).first()
        
        if existing:
            flash('Category already exists!', 'error')
            return redirect(url_for('manage_categories'))
        
        # Get next order number
        max_order = db.session.query(db.func.max(Category.order))\
            .filter_by(user_id=current_user.id).scalar() or 0
        
        new_category = Category(
            name=name,
            color=color,
            icon=icon,
            description=description,
            limit=limit,
            limit_period=limit_period,
            order=max_order + 1,
            user_id=current_user.id
        )
        
        db.session.add(new_category)
        db.session.commit()
        
        flash('Category added successfully!', 'success')
        return redirect(url_for('manage_categories'))
    
    return redirect(url_for('manage_categories'))

@app.route('/edit_category/<int:category_id>', methods=['GET', 'POST'])
@login_required
def edit_category(category_id):
    category = Category.query.get_or_404(category_id)
    
    if category.user_id != current_user.id:
        flash('Unauthorized access', 'error')
        return redirect(url_for('manage_categories'))
    
    if request.method == 'POST':
        old_name = category.name
        category.name = request.form.get('name')
        category.color = request.form.get('color', '#4f46e5')
        category.icon = request.form.get('icon', '📦')
        category.description = request.form.get('description', '')
        category.limit = float(request.form.get('limit', 0))
        category.limit_period = request.form.get('limit_period', 'monthly')
        
        db.session.commit()
        
        flash(f'Category "{old_name}" updated successfully!', 'success')
        return redirect(url_for('manage_categories'))
    
    return render_template('edit_category.html', category=category)

@app.route('/delete_category/<int:category_id>', methods=['GET', 'POST'])
@login_required
def delete_category(category_id):
    category = Category.query.get_or_404(category_id)
    
    if category.user_id != current_user.id:
        flash('Unauthorized access', 'error')
        return redirect(url_for('manage_categories'))
    
    if request.method == 'POST':
        action = request.form.get('action')
        
        if action == 'move_to':
            new_category_id = request.form.get('new_category_id')
            Expense.query.filter_by(
                category_id=category.id, 
                user_id=current_user.id
            ).update({'category_id': new_category_id})
        elif action == 'delete_all':
            Expense.query.filter_by(
                category_id=category.id, 
                user_id=current_user.id
            ).delete()
        
        db.session.delete(category)
        db.session.commit()
        
        flash('Category deleted successfully!', 'success')
        return redirect(url_for('manage_categories'))
    
    expense_count = Expense.query.filter_by(
        category_id=category.id, 
        user_id=current_user.id
    ).count()
    
    other_categories = Category.query.filter(
        Category.id != category.id,
        Category.user_id == current_user.id
    ).all()
    
    return render_template('delete_category.html',
                         category=category,
                         expense_count=expense_count,
                         other_categories=other_categories)

@app.route('/update_category_order', methods=['POST'])
@login_required
def update_category_order():
    data = request.get_json()
    
    for item in data.get('order', []):
        category = Category.query.get(item['id'])
        if category and category.user_id == current_user.id:
            category.order = item['order']
    
    db.session.commit()
    return jsonify({'success': True})

@app.route('/merge_categories', methods=['POST'])
@login_required
def merge_categories():
    data = request.get_json()
    category_ids = data.get('category_ids', [])
    new_name = data.get('new_name', '')
    
    if len(category_ids) < 2:
        return jsonify({'success': False, 'error': 'Select at least 2 categories'})
    
    if not new_name:
        return jsonify({'success': False, 'error': 'Enter a new category name'})
    
    # Get first category's properties
    first_category = Category.query.get(category_ids[0])
    
    # Create new category
    new_category = Category(
        name=new_name,
        color=first_category.color,
        icon=first_category.icon,
        user_id=current_user.id
    )
    db.session.add(new_category)
    db.session.flush()
    
    # Update expenses
    Expense.query.filter(
        Expense.category_id.in_(category_ids),
        Expense.user_id == current_user.id
    ).update({'category_id': new_category.id})
    
    # Delete old categories
    Category.query.filter(
        Category.id.in_(category_ids),
        Category.user_id == current_user.id
    ).delete()
    
    db.session.commit()
    
    return jsonify({'success': True})

# ========== BUDGET MANAGEMENT ==========

@app.route('/budgets')
@login_required
def budgets():
    today = date.today()
    
    # Get all budgets
    monthly_budgets = Budget.query.filter_by(
        user_id=current_user.id,
        period='monthly',
        month=today.month,
        year=today.year
    ).all()
    
    weekly_budgets = Budget.query.filter_by(
        user_id=current_user.id,
        period='weekly'
    ).all()
    
    # Calculate spending for each budget
    for budget in monthly_budgets + weekly_budgets:
        if budget.category_id:
            # Category-specific budget
            budget.spending = Expense.query.filter(
                Expense.user_id == current_user.id,
                Expense.category_id == budget.category_id,
                Expense.type == 'expense'
            ).with_entities(db.func.sum(Expense.base_amount)).scalar() or 0
        else:
            # Total budget
            budget.spending = Expense.query.filter(
                Expense.user_id == current_user.id,
                Expense.type == 'expense'
            ).with_entities(db.func.sum(Expense.base_amount)).scalar() or 0
        
        budget.remaining = budget.amount - budget.spending
    
    categories = Category.query.filter_by(user_id=current_user.id).all()
    
    return render_template('budgets.html',
                         monthly_budgets=monthly_budgets,
                         weekly_budgets=weekly_budgets,
                         categories=categories)

@app.route('/add_budget', methods=['POST'])
@login_required
def add_budget():
    amount = float(request.form.get('amount', 0))
    period = request.form.get('period', 'monthly')
    category_id = request.form.get('category_id')
    
    today = date.today()
    
    # Check if budget already exists
    existing = Budget.query.filter_by(
        user_id=current_user.id,
        period=period,
        category_id=category_id if category_id else None
    ).first()
    
    if existing:
        existing.amount = amount
        existing.month = today.month if period == 'monthly' else None
        existing.year = today.year
    else:
        new_budget = Budget(
            amount=amount,
            period=period,
            month=today.month if period == 'monthly' else None,
            year=today.year,
            category_id=category_id if category_id else None,
            user_id=current_user.id
        )
        db.session.add(new_budget)
    
    db.session.commit()
    flash('Budget updated successfully!', 'success')
    return redirect(url_for('budgets'))

@app.route('/edit_budget', methods=['POST'])
@login_required
def edit_budget():
    budget_id = request.form.get('budget_id')
    amount = float(request.form.get('amount', 0))
    
    budget = Budget.query.filter_by(id=budget_id, user_id=current_user.id).first()
    if budget:
        budget.amount = amount
        db.session.commit()
        flash('Budget updated successfully!', 'success')
    
    return redirect(url_for('budgets'))

@app.route('/delete_budget/<int:budget_id>', methods=['POST'])
@login_required
def delete_budget(budget_id):
    budget = Budget.query.filter_by(id=budget_id, user_id=current_user.id).first()
    if budget:
        db.session.delete(budget)
        db.session.commit()
        flash('Budget deleted successfully!', 'success')
    
    return redirect(url_for('budgets'))

# ========== BIBLE VERSES & TESTIMONIES ==========

@app.route('/verses')
@login_required
def verses():
    """AuraSpend verse management page"""
    # Get verses by context (you'll need to add a 'context' field to your Verse model)
    overspent_verses = Verse.query.filter_by(context='overspent').all()
    warning_verses = Verse.query.filter_by(context='warning').all()
    discipline_verses = Verse.query.filter_by(context='discipline').all()
    
    # If no verses exist, create defaults
    if not any([overspent_verses, warning_verses, discipline_verses]):
        create_default_aura_verses()
        overspent_verses = Verse.query.filter_by(context='overspent').all()
        warning_verses = Verse.query.filter_by(context='warning').all()
        discipline_verses = Verse.query.filter_by(context='discipline').all()
    
    return render_template('verses.html',
                         overspent_verses=overspent_verses,
                         warning_verses=warning_verses,
                         discipline_verses=discipline_verses)

@app.route('/testimonies')
def testimonies():
    public_testimonies = Testimony.query.filter_by(is_public=True)\
        .order_by(Testimony.created_at.desc()).all()
    
    return render_template('testimonies.html', testimonies=public_testimonies)

@app.route('/add_testimony', methods=['GET', 'POST'])
@login_required
def add_testimony():
    from datetime import date
    from models import Testimony, Verse
    
    # ========== GET REQUEST ==========
    if request.method == 'GET':
        # Get recent public testimonies for sidebar
        recent_testimonies = Testimony.query.filter_by(is_public=True)\
            .order_by(Testimony.created_at.desc())\
            .limit(5)\
            .all()
        
        # Get popular stewardship verses for the verse modal
        popular_verses = Verse.query.filter(
            db.or_(
                Verse.tag == 'stewardship',
                Verse.tag == 'provision',
                Verse.tag == 'wisdom'
            )
        ).order_by(db.func.random())\
         .limit(10)\
         .all()
        
        # Check if user has AuraSpend journey to reference
        has_aura_journey = False
        aura_achievements = []
        
        # Get user's AuraSpend budget if exists
        aura_budget = Budget.query.filter_by(
            user_id=current_user.id,
            period='auraspend'
        ).first()
        
        if aura_budget:
            has_aura_journey = True
            
            # Calculate AuraSpend achievements they might want to share
            aura_data = calculate_aura_limits(
                current_user.id,
                aura_budget.amount,
                aura_budget.start_date,
                aura_budget.end_date
            )
            
            # Calculate spending discipline
            total_days = (aura_budget.end_date - aura_budget.start_date).days or 1
            days_completed = max(0, (date.today() - aura_budget.start_date).days)
            
            if days_completed > 7:  # Only show if they've been using it a while
                # Calculate initial vs current daily limit
                initial_limit = aura_budget.amount / total_days
                current_limit = aura_data['daily_limit']
                
                if current_limit < initial_limit:
                    # They've spent less than planned - good discipline!
                    savings_per_day = initial_limit - current_limit
                    total_savings = savings_per_day * days_completed
                    improvement_pct = ((initial_limit - current_limit) / initial_limit) * 100
                    
                    aura_achievements.append({
                        'type': 'savings',
                        'title': 'Daily Spending Discipline',
                        'amount': total_savings,
                        'percentage': improvement_pct,
                        'description': f'Reduced daily spending by {improvement_pct:.1f}%'
                    })
            
            # Calculate streak (consecutive days without overspending)
            # This is simplified - in reality you'd track daily spending
            today = date.today()
            week_ago = today - timedelta(days=7)
            
            recent_expenses = Expense.query.filter(
                Expense.user_id == current_user.id,
                Expense.type == 'expense',
                Expense.date >= week_ago
            ).all()
            
            # Simple streak calculation
            good_days = 0
            for i in range(7):
                day = today - timedelta(days=i)
                day_spending = sum(exp.base_amount for exp in recent_expenses if exp.date == day)
                if day_spending <= aura_data['daily_limit']:
                    good_days += 1
                else:
                    break
            
            if good_days >= 3:
                aura_achievements.append({
                    'type': 'streak',
                    'title': 'Consistent Discipline',
                    'days': good_days,
                    'description': f'{good_days} consecutive days within budget'
                })
        
        # Get today's date for the form
        today = date.today()
        
        return render_template('add_testimony.html',
                             recent_testimonies=recent_testimonies,
                             popular_verses=popular_verses,
                             has_aura_journey=has_aura_journey,
                             aura_achievements=aura_achievements,
                             today=today.strftime('%Y-%m-%d'))
    
    # ========== POST REQUEST ==========
    elif request.method == 'POST':
        try:
            # Get all form data from your comprehensive form
            title = request.form.get('title', '').strip()
            content = request.form.get('content', '').strip()
            time_period = request.form.get('time_period', '')
            amount_saved = request.form.get('amount_saved', '')
            achievement = request.form.get('achievement', '').strip()
            is_public = request.form.get('is_public') == 'on'
            
            # Validate required fields
            if not title:
                flash('Please give your testimony a title', 'danger')
                return redirect(url_for('add_testimony'))
            
            if not content:
                flash('Please share your story in the content field', 'danger')
                return redirect(url_for('add_testimony'))
            
            # Prepare metadata for additional form fields
            metadata = {}
            
            if time_period:
                metadata['time_period'] = time_period
            
            if amount_saved:
                try:
                    metadata['amount_saved'] = float(amount_saved)
                except ValueError:
                    metadata['amount_saved'] = amount_saved
            
            if achievement:
                metadata['achievement'] = achievement
            
            # Check if this references AuraSpend journey
            aura_keywords = ['auraspend', 'daily limit', 'wisdom-based', 'scripture guidance', 'auto-recalculate']
            content_lower = content.lower()
            
            is_aura_related = any(keyword in content_lower for keyword in aura_keywords)
            
            # Create the testimony with metadata
            new_testimony = Testimony(
                title=title,
                content=content,
                user_id=current_user.id,
                is_public=is_public,
                metadata=metadata if metadata else None,
                is_aura_related=is_aura_related
            )
            
            db.session.add(new_testimony)
            db.session.commit()
            
            # ========== AURASPEND COMMUNITY BONUS ==========
            # If testimony is AuraSpend-related and public, give encouragement
            if is_aura_related and is_public:
                # Get a random stewardship verse for encouragement
                stewardship_verse = Verse.query.filter_by(tag='stewardship')\
                    .order_by(db.func.random())\
                    .first()
                
                if stewardship_verse:
                    flash(f'Thank you for sharing your AuraSpend journey!', 'success')
                    flash(f'📖 {stewardship_verse.reference}: {stewardship_verse.text}', 'info')
                    
                    # Optional: Update user's profile with "testimony shared" badge
                    current_user.has_shared_testimony = True
                    db.session.commit()
                else:
                    flash('Thank you for sharing your testimony! Your story will inspire others.', 'success')
            else:
                flash('Thank you for sharing your testimony!', 'success')
            
            # If they included financial impact, show appreciation
            if amount_saved:
                try:
                    amount = float(amount_saved)
                    flash(f'🎉 Amazing! ₹{amount:,.2f} saved through faithful stewardship!', 'success')
                except:
                    pass
            
            return redirect(url_for('testimonies'))
            
        except Exception as e:
            db.session.rollback()
            flash(f'Error saving testimony: {str(e)}', 'danger')
            return redirect(url_for('add_testimony'))
        
# ========== CHALLENGES ==========

@app.route('/challenges')
@login_required
def challenges():
    active_challenges = Challenge.query.all()
    return render_template('challenges.html', challenges=active_challenges)

# ========== EXPORT ==========

@app.route('/export_csv')
@login_required
def export_csv():
    expenses = Expense.query.filter_by(user_id=current_user.id)\
        .order_by(Expense.date.desc()).all()
    
    output = io.StringIO()
    writer = csv.writer(output)
    
    writer.writerow(['Date', 'Type', 'Amount', 'Currency', 'Base Amount', 
                    'Category', 'Payment Method', 'Description'])
    
    for expense in expenses:
        category = Category.query.get(expense.category_id)
        writer.writerow([
            expense.date.strftime('%Y-%m-%d'),
            expense.type,
            expense.amount,
            expense.currency,
            expense.base_amount,
            category.name if category else 'Uncategorized',
            expense.payment_method,
            expense.description
        ])
    
    output.seek(0)
    return send_file(
        io.BytesIO(output.getvalue().encode()),
        mimetype='text/csv',
        as_attachment=True,
        download_name=f'expenses_{datetime.now().strftime("%Y%m%d")}.csv'
    )

@app.route('/export_categories_csv')
@login_required
def export_categories_csv():
    categories = Category.query.filter_by(user_id=current_user.id).all()
    
    output = io.StringIO()
    writer = csv.writer(output)
    
    writer.writerow(['Category Name', 'Color', 'Icon', 'Description', 
                    'Limit', 'Limit Period', 'Transaction Count', 'Total Amount'])
    
    for category in categories:
        count = Expense.query.filter_by(
            category_id=category.id, user_id=current_user.id
        ).count()
        
        total = Expense.query.filter_by(
            category_id=category.id, user_id=current_user.id
        ).with_entities(db.func.sum(Expense.base_amount)).scalar() or 0
        
        writer.writerow([
            category.name,
            category.color,
            category.icon,
            category.description or '',
            category.limit,
            category.limit_period,
            count,
            total
        ])
    
    output.seek(0)
    return send_file(
        io.BytesIO(output.getvalue().encode()),
        mimetype='text/csv',
        as_attachment=True,
        download_name=f'categories_{datetime.now().strftime("%Y%m%d")}.csv'
    )

# ========== SETTINGS ==========

@app.route('/settings', methods=['GET', 'POST'])
@login_required
def settings():
    if request.method == 'POST':
        current_user.base_currency = request.form.get('currency', 'INR')
        current_user.theme = request.form.get('theme', 'dark')
        
        # Handle PIN
        pin = request.form.get('pin', '')
        if pin:
            current_user.pin_hash = generate_password_hash(pin)
        
        db.session.commit()
        flash('Settings updated successfully!', 'success')
        return redirect(url_for('settings'))
    
    return render_template('settings.html')

# ========== ERROR HANDLERS ==========

@app.errorhandler(404)
def not_found_error(error):
    return render_template('404.html'), 404

@app.errorhandler(500)
def internal_error(error):
    db.session.rollback()
    return render_template('500.html'), 500

# ========== INITIALIZE DATABASE ==========

    
    # Create default categories for each user (will be created per user)
    # But create some system-level items
    
    # Create default verses if none exist
    if not Verse.query.first():
        default_verses = [
            ("For which of you, desiring to build a tower, does not first sit down and count the cost, whether he has enough to complete it?", "Luke 14:28", "Planning/budgeting"),
            ("The plans of the diligent lead surely to abundance, but everyone who is hasty comes only to poverty.", "Proverbs 21:5", "Wisdom"),
            ("Honor the LORD with your wealth and with the firstfruits of all your produce; then your barns will be filled with plenty, and your vats will be bursting with wine.", "Proverbs 3:9-10", "God's provision"),
            ("Keep your life free from love of money, and be content with what you have, for he has said, 'I will never leave you nor forsake you.'", "Hebrews 13:5", "Contentment"),
            ("The wise store up choice food and olive oil, but fools gulp theirs down.", "Proverbs 21:20", "Stewardship"),
            ("Do not toil to acquire wealth; be discerning enough to desist.", "Proverbs 23:4", "Wisdom"),
            ("Whoever gathers money little by little makes it grow.", "Proverbs 13:11", "Stewardship"),
            ("And my God will supply every need of yours according to his riches in glory in Christ Jesus.", "Philippians 4:19", "God's provision"),
        ]
        
        for text, reference, tag in default_verses:
            verse = Verse(text=text, reference=reference, tag=tag)
            db.session.add(verse)
    
    # Create default challenges
    if not Challenge.query.first():
        default_challenges = [
            ("No-Spend Day", "Go one full day without spending any money", 1, 0, "no_spend"),
            ("Save ₹500 in 7 Days", "Save ₹500 over the next week", 7, 500, "save_amount"),
            ("Cut Eating Out", "Reduce restaurant spending by 50% this week", 7, 0, "cut_category"),
        ]
        
        for title, desc, days, target, ctype in default_challenges:
            challenge = Challenge(
                title=title,
                description=desc,
                duration_days=days,
                savings_target=target,
                challenge_type=ctype
            )
            db.session.add(challenge)
    
    db.session.commit()

# At the end of your file, before app.run()
with app.app_context():
    db.create_all()   

if __name__ == '__main__':
    app.run(debug=True)