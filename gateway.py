#!/usr/bin/env python3
"""
Trap Network Gateway - Enhanced Edition
Features: Authentication, Meshtastic sync, Events tracking, Multi-menu dashboard
"""
from dotenv import load_dotenv
load_dotenv('/home/mark/mesh-gateway/.env')

import sqlite3
import json
import requests as req_lib
import xml.etree.ElementTree as ET
import csv
from datetime import datetime
from pubsub import pub
import meshtastic.serial_interface
from meshtastic.serial_interface import SerialInterface
from flask import Flask, request, jsonify, render_template, redirect, url_for, session, send_from_directory
from flask_socketio import SocketIO, emit
from twilio.rest import Client
import struct
import os
import subprocess
import smtplib
from email.mime.text import MIMEText
from email.mime.multipart import MIMEMultipart
from werkzeug.utils import secure_filename
from werkzeug.security import generate_password_hash, check_password_hash
from functools import wraps
import time
from difflib import get_close_matches

# gateway_conn = MeshtasticGatewayConnection()
# gateway_conn = None

# ============== CONFIGURATION ==============

TWILIO_ACCOUNT_SID = 'YOUR_ACCOUNT_SID_HERE'
TWILIO_AUTH_TOKEN = 'YOUR_AUTH_TOKEN_HERE'
TWILIO_WHATSAPP_NUMBER = 'whatsapp:+14155238886'
MY_WHATSAPP_NUMBER = 'whatsapp:+64XXXXXXXXX'
MESHTASTIC_PORT = '/dev/ttyACM0'

# ============== EMAIL CONFIGURATION ==============
# SMTP configuration for sending emails
SMTP_SERVER = os.getenv('SMTP_SERVER', 'localhost')
SMTP_PORT = int(os.getenv('SMTP_PORT', '587'))
SMTP_USERNAME = os.getenv('SMTP_USERNAME', '')
SMTP_PASSWORD = os.getenv('SMTP_PASSWORD', '')
SMTP_FROM_EMAIL = os.getenv('SMTP_FROM_EMAIL', 'noreply@irisburn.local')
SMTP_USE_TLS = os.getenv('SMTP_USE_TLS', 'true').lower() == 'true'

# Auth config
MAX_FAILED_LOGINS = 5          # attempts before suspension
SUSPEND_DURATION_SECONDS = 900 # 15 minutes
BASE_URL = os.getenv('BASE_URL', 'http://localhost:5000')

UPLOAD_FOLDER = '/home/mark/uploads'
ALLOWED_EXTENSIONS = {'gpx', 'csv'}


# ============== DATABASE SETUP ==============

def init_database():
    """Initialize SQLite database with all tables"""
    conn = sqlite3.connect('trap_network.db')
    c = conn.cursor()
    
    # Users table - create with basic schema only
    c.execute('''
        CREATE TABLE IF NOT EXISTS users (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            username TEXT UNIQUE NOT NULL,
            password_hash TEXT NOT NULL,
            role TEXT DEFAULT 'user',
            created_date INTEGER
        )
    ''')
    
    # Project admins junction table (many admins per project)
    c.execute('''
        CREATE TABLE IF NOT EXISTS project_admins (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            project_id INTEGER NOT NULL,
            user_id INTEGER NOT NULL,
            assigned_date INTEGER,
            UNIQUE(project_id, user_id)
        )
    ''')
    
    # Trap nodes table
    c.execute('''
        CREATE TABLE IF NOT EXISTS nodes (
            node_id TEXT PRIMARY KEY,
            name TEXT,
            latitude REAL,
            longitude REAL,
            last_seen INTEGER,
            battery_level INTEGER,
            current_state TEXT,
            alert_enabled BOOLEAN DEFAULT 1,
            source TEXT DEFAULT 'meshtastic',
            group_name TEXT,
            snr REAL,
            user_id TEXT,
            long_name TEXT
        )
    ''')
    
    # Add Good Nature summary columns to nodes table
    gn_columns = [
        ("total_strikes", "INTEGER"),
        ("last_synced", "INTEGER"),
        ("operating_rate", "REAL"),
        ("remaining_strikes", "INTEGER"),
        ("date_co2_replaced", "INTEGER"),
        ("remaining_paste", "INTEGER"),
        ("date_paste_replaced", "INTEGER"),
    ]
    for col_name, col_type in gn_columns:
        try:
            c.execute(f"ALTER TABLE nodes ADD COLUMN {col_name} {col_type}")
        except sqlite3.OperationalError:
            pass  # Column already exists


    # Event Types table
    c.execute('''
        CREATE TABLE IF NOT EXISTS event_types (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            event_type TEXT UNIQUE NOT NULL,
            event_description TEXT
        )
   ''')

    # Trap events table
    c.execute('''
        CREATE TABLE IF NOT EXISTS trap_events (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            trap_name TEXT,
            group_name TEXT,
            event_time INTEGER,
            event_type TEXT,
            temperature REAL,
            accel_x REAL,
            accel_y REAL,
            accel_z REAL,
            magnitude REAL,
            battery_level INTEGER,
            notes TEXT
        )
    ''')
    
    # Accelerometer telemetry table
    c.execute('''
        CREATE TABLE IF NOT EXISTS telemetry (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            node_id TEXT,
            timestamp INTEGER,
            state TEXT,
            accel_x REAL,
            accel_y REAL,
            accel_z REAL,
            magnitude REAL,
            battery_level INTEGER,
            FOREIGN KEY (node_id) REFERENCES nodes(node_id)
        )
    ''')
    
    # Alerts table
    c.execute('''
        CREATE TABLE IF NOT EXISTS alerts (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            node_id TEXT,
            timestamp INTEGER,
            alert_type TEXT,
            message TEXT,
            acknowledged BOOLEAN DEFAULT 0,
            FOREIGN KEY (node_id) REFERENCES nodes(node_id)
        )
    ''')
    
    # GPX imports table
    c.execute('''
        CREATE TABLE IF NOT EXISTS gpx_imports (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            filename TEXT,
            import_date INTEGER,
            nodes_imported INTEGER,
            nodes_updated INTEGER
        )
    ''')
    
    # System settings table
    c.execute('''
        CREATE TABLE IF NOT EXISTS settings (
            key TEXT PRIMARY KEY,
            value TEXT
        )
    ''')
    
    # Groups table
    c.execute('''
        CREATE TABLE IF NOT EXISTS groups (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            name TEXT UNIQUE NOT NULL,
            description TEXT,
            color TEXT DEFAULT '#3498db'
        )
    ''')

    # Default group
    c.execute('''
        INSERT OR IGNORE INTO groups (name, description, color)
        VALUES ('Ungrouped', 'Default group', '#95a5a6')
    ''')

    # Set default timezone
    c.execute('''
        INSERT OR IGNORE INTO settings (key, value)
        VALUES ('timezone', 'Pacific/Auckland')
    ''')
    
    # Projects table
    c.execute('''
        CREATE TABLE IF NOT EXISTS projects (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            name TEXT UNIQUE NOT NULL,
            description TEXT,
            created_by INTEGER REFERENCES users(id),
            created_date INTEGER
        )
    ''')

    # Seed default project for existing data
    c.execute('''
        INSERT OR IGNORE INTO projects (id, name, description, created_date)
        VALUES (1, 'Irisburn Valleys', 'Default project for existing Irisburn data', ?)
    ''', (int(datetime.now().timestamp()),))

    # Billing Plans table
    c.execute('''
        CREATE TABLE IF NOT EXISTS billing_plans (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            name TEXT UNIQUE NOT NULL,
            slug TEXT UNIQUE NOT NULL,
            description TEXT,
            max_projects INTEGER,
            max_users INTEGER,
            max_traps INTEGER,
            price_cents INTEGER DEFAULT 0,
            created_date INTEGER
        )
    ''')

    # Insert default billing plans
    default_plans = [
        ('Home User', 'home_user', 'Perfect for small DIY projects', 1, 2, 5, 0),
        ('Small Community', 'small_community', 'Small community monitoring', 1, 20, 100, 0),
        ('Large Community', 'large_community', 'Large community network', 5, 100, 500, 0),
    ]
    for plan in default_plans:
        c.execute('''
            INSERT OR IGNORE INTO billing_plans (name, slug, description, max_projects, max_users, max_traps, price_cents, created_date)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?)
        ''', (*plan, int(datetime.now().timestamp())))

    # Subscriptions table
    c.execute('''
        CREATE TABLE IF NOT EXISTS subscriptions (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            project_id INTEGER NOT NULL REFERENCES projects(id),
            billing_plan_id INTEGER NOT NULL REFERENCES billing_plans(id),
            start_date INTEGER,
            end_date INTEGER,
            renewal_date INTEGER,
            status TEXT DEFAULT 'active',
            stripe_subscription_id TEXT,
            UNIQUE(project_id)
        )
    ''')

    # Feature Flags table
    c.execute('''
        CREATE TABLE IF NOT EXISTS feature_flags (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            project_id INTEGER NOT NULL REFERENCES projects(id),
            feature_key TEXT NOT NULL,
            enabled BOOLEAN DEFAULT 1,
            value TEXT,
            UNIQUE(project_id, feature_key)
        )
    ''')
    # Seed Collection table — beech mast seed rain data (DOC seed monitoring).
    # Only one MonitoringPlace is stored at a time; importing replaces all rows.
    c.execute('''
        CREATE TABLE IF NOT EXISTS seed_collection (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            monitoring_place TEXT,
            date_collected INTEGER,
            species_name TEXT,
            average INTEGER,
            cumsum_year INTEGER
        )
    ''')

    # Trap lookup tables
    c.execute('''
        CREATE TABLE IF NOT EXISTS trap_types (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            name TEXT NOT NULL,
            project_id INTEGER NOT NULL REFERENCES projects(id),
            UNIQUE(project_id, name)
        )
    ''')

    c.execute('''
        CREATE TABLE IF NOT EXISTS trap_groups (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            name TEXT NOT NULL,
            project_id INTEGER NOT NULL REFERENCES projects(id),
            UNIQUE(project_id, name)
        )
    ''')

    # Seed trap types and groups from existing node data
    try:
        c.execute("ALTER TABLE nodes ADD COLUMN trap_type TEXT")
    except sqlite3.OperationalError:
        pass

    c.execute("SELECT DISTINCT trap_type FROM nodes WHERE COALESCE(TRIM(trap_type), '') <> ''")
    existing_types = [row[0] for row in c.fetchall() if row[0]]
    for trap_type in existing_types:
        c.execute('INSERT OR IGNORE INTO trap_types (name, project_id) VALUES (?, 1)', (trap_type,))
    if not existing_types:
        c.execute('INSERT OR IGNORE INTO trap_types (name, project_id) VALUES (?, 1)', ('Good Nature A24',))

    c.execute("SELECT DISTINCT group_name FROM nodes WHERE COALESCE(TRIM(group_name), '') <> ''")
    existing_groups = [row[0] for row in c.fetchall() if row[0]]
    for group_name in existing_groups:
        c.execute('INSERT OR IGNORE INTO trap_groups (name, project_id) VALUES (?, 1)', (group_name,))
    if not existing_groups:
        c.execute('INSERT OR IGNORE INTO trap_groups (name, project_id) VALUES (?, 1)', ('Ungrouped',))

    # Seed default subscription for project 1 with Home User plan
    c.execute('''
        SELECT id FROM subscriptions WHERE project_id = 1
    ''')
    if not c.fetchone():
        c.execute('''
            SELECT id FROM billing_plans WHERE slug = 'home_user'
        ''')
        plan_id = c.fetchone()[0]
        c.execute('''
            INSERT INTO subscriptions (project_id, billing_plan_id, start_date, renewal_date, status)
            VALUES (1, ?, ?, ?, 'active')
        ''', (plan_id, int(datetime.now().timestamp()), int(datetime.now().timestamp())))

    # Add project_id to groups if not exists
    try:
        c.execute("ALTER TABLE groups ADD COLUMN project_id INTEGER REFERENCES projects(id)")
    except sqlite3.OperationalError:
        pass

    # Set all existing groups to project 1
    c.execute("UPDATE groups SET project_id = 1 WHERE project_id IS NULL")

    # Add project_id to nodes if not exists
    try:
        c.execute("ALTER TABLE nodes ADD COLUMN project_id INTEGER REFERENCES projects(id)")
    except sqlite3.OperationalError:
        pass

    # Set all existing nodes to project 1
    c.execute("UPDATE nodes SET project_id = 1 WHERE project_id IS NULL")

    # ========== MIGRATIONS (Run before creating default records) ==========
    
    # Migration: Add email columns to users table
    try:
        c.execute("ALTER TABLE users ADD COLUMN email TEXT")
    except sqlite3.OperationalError:
        pass
    try:
        c.execute("ALTER TABLE users ADD COLUMN email_verified BOOLEAN DEFAULT 0")
    except sqlite3.OperationalError:
        pass
    try:
        c.execute("ALTER TABLE users ADD COLUMN verification_token TEXT")
    except sqlite3.OperationalError:
        pass
    try:
        c.execute("ALTER TABLE users ADD COLUMN status TEXT DEFAULT 'active'")
    except sqlite3.OperationalError:
        pass
    try:
        c.execute("ALTER TABLE nodes ADD COLUMN description TEXT")
    except sqlite3.OperationalError:
        pass
    try:
        c.execute("ALTER TABLE trap_events ADD COLUMN import_date INTEGER")
    except sqlite3.OperationalError:
        pass
    try:
        c.execute("ALTER TABLE users ADD COLUMN failed_login_attempts INTEGER DEFAULT 0")
    except sqlite3.OperationalError:
        pass
    try:
        c.execute("ALTER TABLE users ADD COLUMN last_failed_login INTEGER")
    except sqlite3.OperationalError:
        pass
    try:
        c.execute("ALTER TABLE users ADD COLUMN suspended_until INTEGER")
    except sqlite3.OperationalError:
        pass
    # Ensure all existing users are active
    c.execute("UPDATE users SET status = 'active' WHERE status IS NULL")

    # Migration: Add created_by to projects table
    try:
        c.execute("ALTER TABLE projects ADD COLUMN created_by INTEGER REFERENCES users(id)")
    except sqlite3.OperationalError:
        pass

    # Migration: Add FOREIGN KEY constraints to project_admins if not present
    try:
        c.execute("ALTER TABLE project_admins ADD COLUMN project_id_fk INTEGER REFERENCES projects(id)")
    except sqlite3.OperationalError:
        pass
    try:
        c.execute("ALTER TABLE project_admins ADD COLUMN user_id_fk INTEGER REFERENCES users(id)")
    except sqlite3.OperationalError:
        pass

    # Migration: Migrate existing 'admin' role to 'superuser'
    c.execute("UPDATE users SET role = 'superuser' WHERE role = 'admin'")

    # ========== Create default records (after migrations) ==========

    # Create default superuser (password: admin123)
    try:
        c.execute('''
            INSERT INTO users (username, password_hash, role, email_verified, created_date)
            VALUES (?, ?, ?, ?, ?)
        ''', ('admin', generate_password_hash('admin123'), 'superuser', 1, int(datetime.now().timestamp())))
    except sqlite3.IntegrityError:
        pass  # Admin already exists

    conn.commit()
    conn.close()

init_database()

# Create upload folder
os.makedirs(UPLOAD_FOLDER, exist_ok=True)

# ============== BILLING HELPERS ==============

def ensure_lookup_record(conn, table_name, value, project_id=1):
    if value is None:
        return None
    value = str(value).strip()
    if not value:
        return None

    c = conn.cursor()
    c.execute(f'SELECT id FROM {table_name} WHERE project_id = ? AND name = ?', (project_id, value))
    if c.fetchone():
        return value

    c.execute(f'INSERT INTO {table_name} (name, project_id) VALUES (?, ?)', (value, project_id))
    return value


def get_project_plan(project_id):
    """Get the current billing plan for a project"""
    conn = sqlite3.connect('trap_network.db')
    c = conn.cursor()
    
    c.execute('''
        SELECT bp.* FROM billing_plans bp
        JOIN subscriptions s ON bp.id = s.billing_plan_id
        WHERE s.project_id = ? AND s.status = 'active'
    ''', (project_id,))
    
    row = c.fetchone()
    conn.close()
    
    if not row:
        return None
    
    return {
        'id': row[0],
        'name': row[1],
        'slug': row[2],
        'description': row[3],
        'max_projects': row[4],
        'max_users': row[5],
        'max_traps': row[6],
        'price_cents': row[7]
    }

def check_feature_quota(project_id, feature_name, current_count):
    """Check if adding one more item would exceed quota"""
    plan = get_project_plan(project_id)
    
    if not plan:
        # No subscription = default (Home User) limits
        plan = {
            'max_projects': 1,
            'max_users': 2,
            'max_traps': 5
        }
    
    # Check against plan limits
    if feature_name == 'traps':
        return current_count < plan['max_traps']
    elif feature_name == 'users':
        return current_count < plan['max_users']
    elif feature_name == 'projects':
        return current_count < plan['max_projects']
    
    return True

def get_feature_limits(project_id):
    """Get current usage and limits for a project"""
    conn = sqlite3.connect('trap_network.db')
    c = conn.cursor()
    
    plan = get_project_plan(project_id)
    if not plan:
        plan = {
            'max_projects': 1,
            'max_users': 2,
            'max_traps': 5
        }
    
    # Count current resources
    c.execute('SELECT COUNT(*) FROM nodes WHERE project_id = ?', (project_id,))
    trap_count = c.fetchone()[0]
    
    c.execute('SELECT COUNT(*) FROM project_admins WHERE project_id = ?', (project_id,))
    user_count = c.fetchone()[0]
    
    conn.close()
    
    return {
        'max_traps': plan['max_traps'],
        'trap_count': trap_count,
        'trap_percentage': int((trap_count / plan['max_traps']) * 100) if plan['max_traps'] > 0 else 0,
        'max_users': plan['max_users'],
        'user_count': user_count,
        'user_percentage': int((user_count / plan['max_users']) * 100) if plan['max_users'] > 0 else 0,
        'max_projects': plan['max_projects'],
    }

# ============== EMAIL UTILITY ==============

def send_email(to_email, subject, body, html_body=None):
    """Send an email via SMTP"""
    try:
        if SMTP_SERVER == 'localhost' or not SMTP_USERNAME:
            print(f"[EMAIL] To: {to_email}, Subject: {subject}")
            print(f"[EMAIL BODY] {body[:200]}")
            return True
        
        msg = MIMEMultipart('alternative')
        msg['Subject'] = subject
        msg['From'] = SMTP_FROM_EMAIL
        msg['To'] = to_email
        
        # Attach plain text and HTML versions
        msg.attach(MIMEText(body, 'plain'))
        if html_body:
            msg.attach(MIMEText(html_body, 'html'))
        
        # Send email
        with smtplib.SMTP(SMTP_SERVER, SMTP_PORT) as server:
            if SMTP_USE_TLS:
                server.starttls()
            if SMTP_USERNAME and SMTP_PASSWORD:
                server.login(SMTP_USERNAME, SMTP_PASSWORD)
            server.send_message(msg)
        
        print(f"[EMAIL SENT] To: {to_email}, Subject: {subject}")
        return True
    except Exception as e:
        print(f"[EMAIL ERROR] Failed to send email to {to_email}: {str(e)}")
        return False

# ============== FLASK WEB SERVER ==============

app = Flask(__name__)

@app.route('/images/<path:filename>')
def serve_image(filename):
    return send_from_directory('/home/mark/mesh-gateway/images', filename)

# -----------------------------
# TILE PROXY + CACHE
# -----------------------------
TILE_CACHE_DIR = '/home/mark/mesh-gateway/tile_cache'
TILE_CACHE_DAYS = 30
TILE_SOURCES = {
    'osm':    'https://tile.openstreetmap.org/{z}/{x}/{y}.png',
    'linz50': f'https://tiles-a.data-cdn.linz.govt.nz/services;key={{LINZ_KEY}}/tiles/v4/layer=50767/EPSG:3857/{{z}}/{{x}}/{{y}}.png',
    'linz250':f'https://tiles-a.data-cdn.linz.govt.nz/services;key={{LINZ_KEY}}/tiles/v4/layer=50798/EPSG:3857/{{z}}/{{x}}/{{y}}.png',
}

@app.route('/tile_proxy/<source>/<int:z>/<int:x>/<int:y>.png')
def tile_proxy(source, z, x, y):
    import time
    if source not in TILE_SOURCES:
        return 'Unknown tile source', 404
    cache_path = os.path.join(TILE_CACHE_DIR, source, str(z), str(x), f'{y}.png')

    # Always serve from cache if it exists — no network call needed.
    # Cached tiles are served regardless of age so the map works offline
    # and without any latency from upstream checks.
    if os.path.exists(cache_path):
        return send_from_directory(os.path.dirname(cache_path), f'{y}.png',
                                   mimetype='image/png')

    # Tile not in cache — fetch from upstream and store it.
    LINZ_KEY = 'ccb79984b9d846849bc57dc958ccf776'
    url = TILE_SOURCES[source].format(z=z, x=x, y=y, LINZ_KEY=LINZ_KEY)
    try:
        resp = req_lib.get(url, timeout=15, headers={
            'User-Agent': 'TrapNetworkGateway/1.0 tile-cache-proxy'
        })
        if resp.status_code != 200:
            app.logger.warning(f'Tile upstream {resp.status_code}: {url}')
            return f'Upstream error {resp.status_code}', resp.status_code
        os.makedirs(os.path.dirname(cache_path), exist_ok=True)
        with open(cache_path, 'wb') as f:
            f.write(resp.content)
        return send_from_directory(os.path.dirname(cache_path), f'{y}.png',
                                   mimetype='image/png')
    except Exception as e:
        app.logger.error(f'Tile proxy error {source}/{z}/{x}/{y}: {e}')
        # If upstream fails and we have no cache, return a transparent tile
        # so the map doesn't show broken image icons
        return b'', 204


@app.after_request
def add_ngrok_header(response):
    response.headers['ngrok-skip-browser-warning'] = 'true'
    return response
app.config['SECRET_KEY'] = 'your-secret-key-change-this-in-production'
app.config['UPLOAD_FOLDER'] = UPLOAD_FOLDER
socketio = SocketIO(app, cors_allowed_origins="*")

# ============== AUTHENTICATION ==============

def login_required(f):
    @wraps(f)
    def decorated_function(*args, **kwargs):
        if 'user_id' not in session:
            return redirect(url_for('login'))
        return f(*args, **kwargs)
    return decorated_function

def admin_required(f):
    @wraps(f)
    def decorated_function(*args, **kwargs):
        if 'user_id' not in session:
            return redirect(url_for('login'))
        
        conn = sqlite3.connect('trap_network.db')
        c = conn.cursor()
        c.execute('SELECT role FROM users WHERE id = ?', (session['user_id'],))
        row = c.fetchone()
        conn.close()
        
        # Admin means superuser or any project_admin
        if not row or row[0] not in ['superuser', 'project_admin']:
            return jsonify({'error': 'Admin access required'}), 403
        
        return f(*args, **kwargs)
    return decorated_function

def superuser_required(f):
    @wraps(f)
    def decorated_function(*args, **kwargs):
        if 'user_id' not in session:
            return redirect(url_for('login'))
        
        conn = sqlite3.connect('trap_network.db')
        c = conn.cursor()
        c.execute('SELECT role FROM users WHERE id = ?', (session['user_id'],))
        row = c.fetchone()
        conn.close()
        
        if not row or row[0] != 'superuser':
            return jsonify({'error': 'Superuser access required'}), 403
        
        return f(*args, **kwargs)
    return decorated_function

def project_admin_required(project_id=None):
    """Decorator to check if user is admin of a specific project"""
    def decorator(f):
        @wraps(f)
        def decorated_function(*args, **kwargs):
            if 'user_id' not in session:
                return redirect(url_for('login'))
            
            conn = sqlite3.connect('trap_network.db')
            c = conn.cursor()
            c.execute('SELECT role FROM users WHERE id = ?', (session['user_id'],))
            row = c.fetchone()
            
            # Superuser can access any project
            if row and row[0] == 'superuser':
                conn.close()
                return f(*args, **kwargs)
            
            # Check if user is project_admin of the specified project
            if project_id:
                c.execute('''
                    SELECT id FROM project_admins 
                    WHERE project_id = ? AND user_id = ?
                ''', (project_id, session['user_id']))
                if c.fetchone():
                    conn.close()
                    return f(*args, **kwargs)
            
            conn.close()
            return jsonify({'error': 'Project admin access required'}), 403
        return decorated_function
    return decorator

@app.route('/login', methods=['GET', 'POST'])
def login():
    if request.method == 'POST':
        username = request.form.get('username')
        password = request.form.get('password')
        now = int(datetime.now().timestamp())

        conn = sqlite3.connect('trap_network.db')
        c = conn.cursor()
        c.execute('''SELECT id, password_hash, role, status, failed_login_attempts,
                            suspended_until, email_verified
                     FROM users WHERE username = ?''', (username,))
        row = c.fetchone()

        if not row:
            conn.close()
            return render_template('login.html', error='Invalid credentials')

        user_id, pw_hash, role, status, failed_attempts, suspended_until, email_verified = row

        # Check suspension
        if status == 'suspended':
            if suspended_until and now < suspended_until:
                remaining = (suspended_until - now) // 60
                conn.close()
                return render_template('login.html',
                    error=f'Account suspended. Try again in {remaining} minute(s).')
            else:
                # Suspension expired — lift it
                c.execute('''UPDATE users SET status = 'active', failed_login_attempts = 0,
                             suspended_until = NULL WHERE id = ?''', (user_id,))
                conn.commit()
                status = 'active'

        # Check other blocking statuses
        if status == 'pending':
            conn.close()
            return render_template('login.html',
                error='Please verify your email address before logging in.')
        if status == 'unverified':
            conn.close()
            return render_template('login.html',
                error='Your account is awaiting admin approval.')
        if status == 'rejected':
            conn.close()
            return render_template('login.html',
                error='Your account request was not approved. Please contact the project admin.')
        if status == 'disabled':
            conn.close()
            return render_template('login.html',
                error='Your account has been disabled. Please contact the project admin.')

        # Check password
        if not check_password_hash(pw_hash, password):
            failed_attempts = (failed_attempts or 0) + 1
            if failed_attempts >= MAX_FAILED_LOGINS:
                c.execute('''UPDATE users SET failed_login_attempts = ?,
                             last_failed_login = ?, status = 'suspended',
                             suspended_until = ?
                             WHERE id = ?''',
                          (failed_attempts, now, now + SUSPEND_DURATION_SECONDS, user_id))
                conn.commit()
                conn.close()
                return render_template('login.html',
                    error=f'Too many failed attempts. Account suspended for {SUSPEND_DURATION_SECONDS // 60} minutes.')
            else:
                c.execute('''UPDATE users SET failed_login_attempts = ?,
                             last_failed_login = ? WHERE id = ?''',
                          (failed_attempts, now, user_id))
                conn.commit()
                conn.close()
                remaining = MAX_FAILED_LOGINS - failed_attempts
                return render_template('login.html',
                    error=f'Invalid credentials. {remaining} attempt(s) remaining.')

        # Successful login — reset failed attempts
        c.execute('''UPDATE users SET failed_login_attempts = 0,
                     last_failed_login = NULL WHERE id = ?''', (user_id,))
        conn.commit()
        conn.close()

        session['user_id'] = user_id
        session['username'] = username
        session['role'] = role
        return redirect(url_for('index'))

    return render_template('login.html')

@app.route('/logout')
def logout():
    session.clear()
    return redirect(url_for('login'))


@app.route('/register', methods=['GET', 'POST'])
def register():
    if request.method == 'POST':
        username = request.form.get('username', '').strip()
        email = request.form.get('email', '').strip().lower()
        password = request.form.get('password', '')
        confirm = request.form.get('confirm_password', '')

        # Basic validation
        if not username or not email or not password:
            return render_template('register.html', error='All fields are required.')
        if len(username) < 3:
            return render_template('register.html', error='Username must be at least 3 characters.')
        if len(password) < 8:
            return render_template('register.html', error='Password must be at least 8 characters.')
        if password != confirm:
            return render_template('register.html', error='Passwords do not match.')
        if '@' not in email:
            return render_template('register.html', error='Please enter a valid email address.')

        import secrets
        token = secrets.token_urlsafe(32)
        now = int(datetime.now().timestamp())

        conn = sqlite3.connect('trap_network.db')
        c = conn.cursor()
        # Check for existing username or email
        c.execute('SELECT id FROM users WHERE username = ?', (username,))
        if c.fetchone():
            conn.close()
            return render_template('register.html', error='Username already taken.')
        c.execute('SELECT id FROM users WHERE email = ?', (email,))
        if c.fetchone():
            conn.close()
            return render_template('register.html', error='Email address already registered.')

        try:
            c.execute('''
                INSERT INTO users (username, password_hash, role, email, email_verified,
                                   verification_token, status, failed_login_attempts, created_date)
                VALUES (?, ?, 'user', ?, 0, ?, 'pending', 0, ?)
            ''', (username, generate_password_hash(password), email, token, now))
            conn.commit()
        except sqlite3.IntegrityError as e:
            conn.close()
            return render_template('register.html', error='Registration failed. Please try again.')
        conn.close()

        # Send verification email
        verify_url = f"{BASE_URL}/verify-email/{token}"
        send_email(
            to_email=email,
            subject='Trap Network — Verify your email address',
            body=f"Hi {username},\n\nPlease verify your email by visiting:\n{verify_url}\n\nThis link does not expire.",
            html_body=f"""
                <p>Hi <strong>{username}</strong>,</p>
                <p>Thanks for registering with Trap Network. Please verify your email address:</p>
                <p><a href="{verify_url}" style="background:#27ae60;color:white;padding:10px 20px;
                    border-radius:6px;text-decoration:none;display:inline-block;">
                    Verify Email Address
                </a></p>
                <p>If the button doesn't work, copy this link:<br>{verify_url}</p>
            """
        )

        return render_template('register.html',
            success='Registration successful! Please check your email to verify your address.')

    return render_template('register.html')


@app.route('/verify-email/<token>')
def verify_email(token):
    conn = sqlite3.connect('trap_network.db')
    c = conn.cursor()
    c.execute('SELECT id, username, email, status FROM users WHERE verification_token = ?', (token,))
    row = c.fetchone()

    if not row:
        conn.close()
        return render_template('login.html', error='Invalid or expired verification link.')

    user_id, username, email, status = row

    if status != 'pending':
        conn.close()
        return render_template('login.html',
            error='This link has already been used. Please log in or contact the admin.')

    # Mark email verified, move to unverified (awaiting admin approval)
    c.execute('''UPDATE users SET email_verified = 1, status = 'unverified',
                 verification_token = NULL WHERE id = ?''', (user_id,))
    conn.commit()

    # Notify all superusers and project admins by email
    c.execute('''SELECT email FROM users
                 WHERE role IN ('superuser', 'project_admin')
                 AND email IS NOT NULL AND status = 'active' ''')
    admin_emails = [r[0] for r in c.fetchall()]
    conn.close()

    approve_url = f"{BASE_URL}/"
    for admin_email in admin_emails:
        send_email(
            to_email=admin_email,
            subject=f'Trap Network — New user awaiting approval: {username}',
            body=f"A new user has verified their email and is awaiting approval.\n\nUsername: {username}\nEmail: {email}\n\nLog in to approve or reject: {approve_url}",
            html_body=f"""
                <p>A new user has verified their email and is awaiting approval.</p>
                <table style="margin:16px 0; border-collapse:collapse;">
                    <tr><td style="padding:4px 12px 4px 0;font-weight:600;">Username</td><td>{username}</td></tr>
                    <tr><td style="padding:4px 12px 4px 0;font-weight:600;">Email</td><td>{email}</td></tr>
                </table>
                <p><a href="{approve_url}" style="background:#3498db;color:white;padding:10px 20px;
                    border-radius:6px;text-decoration:none;display:inline-block;">
                    Review in Admin Panel
                </a></p>
            """
        )

    return render_template('login.html',
        success='Email verified! Your account is now awaiting admin approval. You will be notified by email.')


@app.route('/api/users/<int:user_id>/status', methods=['PUT'])
@login_required
def update_user_status(user_id):
    if session.get('role') not in ('superuser', 'project_admin'):
        return jsonify({'error': 'Unauthorised'}), 403
    data = request.json
    new_status = data.get('status')
    valid_statuses = ('active', 'disabled', 'suspended', 'rejected')
    if new_status not in valid_statuses:
        return jsonify({'error': f'Invalid status. Must be one of: {", ".join(valid_statuses)}'}), 400

    conn = sqlite3.connect('trap_network.db')
    c = conn.cursor()
    c.execute('SELECT username, email, status FROM users WHERE id = ?', (user_id,))
    row = c.fetchone()
    if not row:
        conn.close()
        return jsonify({'error': 'User not found'}), 404

    username, email, old_status = row
    now = int(datetime.now().timestamp())
    suspended_until = now + SUSPEND_DURATION_SECONDS if new_status == 'suspended' else None

    c.execute('''UPDATE users SET status = ?, suspended_until = ?
                 WHERE id = ?''', (new_status, suspended_until, user_id))
    conn.commit()
    conn.close()

    # Notify user by email
    if email:
        messages = {
            'active': ('Trap Network — Account approved',
                       f'Hi {username},\n\nYour account has been approved. You can now log in at {BASE_URL}/login',
                       f'<p>Hi <strong>{username}</strong>,</p><p>Your account has been approved. <a href="{BASE_URL}/login">Log in here</a>.</p>'),
            'rejected': ('Trap Network — Account request declined',
                         f'Hi {username},\n\nUnfortunately your account request was not approved. Please contact the project admin if you believe this is an error.',
                         f'<p>Hi <strong>{username}</strong>,</p><p>Unfortunately your account request was not approved. Please contact the project admin if you believe this is an error.</p>'),
            'disabled': ('Trap Network — Account disabled',
                         f'Hi {username},\n\nYour account has been disabled. Please contact the project admin.',
                         f'<p>Hi <strong>{username}</strong>,</p><p>Your account has been disabled. Please contact the project admin.</p>'),
            'suspended': ('Trap Network — Account suspended',
                          f'Hi {username},\n\nYour account has been temporarily suspended. Please try again later.',
                          f'<p>Hi <strong>{username}</strong>,</p><p>Your account has been temporarily suspended. Please try again later.</p>'),
        }
        subj, body, html = messages[new_status]
        send_email(email, subj, body, html)

    return jsonify({'status': 'ok', 'new_status': new_status})


def sync_meshtastic_nodes():
    global mesh_interface

    try:
        if not mesh_interface:
            print("❌ No Meshtastic connection")
            return {
                "success": False,
                "message": "No Meshtastic connection",
                "nodes_received": 0,
                "nodes_updated": 0
            }
        nodes = mesh_interface.nodes or {}

        print(f"DEBUG: nodes received = {len(nodes)}")

        if not nodes:
            return {
                "success": False,
                "message": "No nodes received from Meshtastic",
                "nodes_received": 0,
                "nodes_updated": 0
            }
        conn = sqlite3.connect('trap_network.db')
        c = conn.cursor()

        nodes_updated = 0

        for node_id, node in nodes.items():
            user = node.get('user', {})
            position = node.get('position', {})
            device_metrics = node.get('deviceMetrics', {})

            battery = device_metrics.get('batteryLevel')
            state = node.get('state') or 'UNKNOWN'

            name = user.get('longName') or user.get('shortName') or node_id
            lat = position.get('latitude')
            lon = position.get('longitude')
            last_seen = node.get('lastHeard')

            c.execute('''
                INSERT INTO nodes (
                    node_id, name, latitude, longitude,
                    last_seen, battery_level, current_state, source
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, 'meshtastic')
                ON CONFLICT(node_id) DO UPDATE SET
                    name = excluded.name,
                    latitude = excluded.latitude,
                    longitude = excluded.longitude,
                    last_seen = excluded.last_seen,
                    battery_level = COALESCE(excluded.battery_level, nodes.battery_level),
                    current_state = COALESCE(excluded.current_state, nodes.current_state)
            ''', (
                node_id,
                name,
                lat,
                lon,
                last_seen,
                battery,
                state
            ))

            nodes_updated += 1

        conn.commit()
        conn.close()

        print(f"✓ Synced {nodes_updated} nodes")
        return {
            "success": True,
            "message": f"Synced {nodes_updated} traps",
            "nodes_received": len(nodes),
            "nodes_updated": nodes_updated
        }

    except Exception as e:
        print("Sync error:", e)
        return {
            "success": False,
            "message": f"Sync error: {str(e)}",
            "nodes_received": 0,
            "nodes_updated": 0
        }


def on_mesh_text_receive(packet, interface):
    """Handle text message packets"""
    try:
        text = packet['decoded']['text']
        from_id = packet.get('fromId', 'unknown')
        
        if text.startswith('TRAP:'):
            parse_trap_telemetry_text(text, from_id)
        
    except Exception as e:
        print(f"Error processing text: {e}")

def parse_trap_telemetry_text(text, from_id):
    """Parse text format: TRAP:5d18:TRIGGERED:12.34:1.2,-0.5,9.8"""
    parts = text.split(':')
    
    if len(parts) >= 5:
        node_id = parts[1]
        state = parts[2]
        magnitude = float(parts[3])
        coords = parts[4].split(',')
        
        accel_x = float(coords[0])
        accel_y = float(coords[1])
        accel_z = float(coords[2])
        
        store_accelerometer_data(node_id, accel_x, accel_y, accel_z, state)

def store_accelerometer_data(node_id, x, y, z, state='UNKNOWN', battery=None, timestamp=None, temperature=None):
    """Store accelerometer data and create event"""
    
    if timestamp is None:
        timestamp = int(datetime.now().timestamp())
    
    magnitude = (x**2 + y**2 + z**2) ** 0.5
    
    conn = sqlite3.connect('trap_network.db')
    c = conn.cursor()
    
    # Get node info
    c.execute('SELECT name, group_name FROM nodes WHERE node_id = ?', (node_id,))
    node_info = c.fetchone()
    trap_name = node_info[0] if node_info else node_id
    group_name = node_info[1] if node_info and node_info[1] else 'Ungrouped'
    
    # Insert telemetry
    c.execute('''
        INSERT INTO telemetry (node_id, timestamp, state, accel_x, accel_y, accel_z, magnitude, battery_level)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?)
    ''', (node_id, timestamp, state, x, y, z, magnitude, battery))
    
    # Insert trap event
    c.execute('''
        INSERT INTO trap_events (trap_name, group_name, event_time, event_type, temperature, 
                                 accel_x, accel_y, accel_z, magnitude, battery_level)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
    ''', (trap_name, group_name, timestamp, state, temperature, x, y, z, magnitude, battery))
    
    # Update node status
    c.execute('''
        INSERT INTO nodes (node_id, last_seen, battery_level, current_state, source)
        VALUES (?, ?, ?, ?, 'meshtastic')
        ON CONFLICT(node_id) DO UPDATE SET
            last_seen = excluded.last_seen,
            battery_level = excluded.battery_level,
            current_state = excluded.current_state
    ''', (node_id, timestamp, battery, state))
    
    conn.commit()
    conn.close()
    
    # Check for alerts
    check_alerts(node_id, state, battery)
    
    print(f"📊 Event: {trap_name} - {state}, mag={magnitude:.2f}")

def check_alerts(node_id, state, battery):
    """Evaluate alert conditions"""
    conn = sqlite3.connect('trap_network.db')
    c = conn.cursor()
    
    c.execute('SELECT name, alert_enabled FROM nodes WHERE node_id = ?', (node_id,))
    row = c.fetchone()
    
    if not row or not row[1]:
        conn.close()
        return
    
    node_name = row[0] or node_id
    alerts = []
    
    if state == 'TRIGGERED':
        alerts.append({
            'type': 'TRAP_TRIGGERED',
            'message': f'🎯 Trap {node_name} has been triggered!'
        })
    
    if state == 'TAMPERED':
        alerts.append({
            'type': 'TRAP_TAMPERED',
            'message': f'⚠️ Trap {node_name} may have been tampered with'
        })
    
    if battery is not None and battery < 20:
        alerts.append({
            'type': 'LOW_BATTERY',
            'message': f'🔋 Trap {node_name} battery low: {battery}%'
        })
    
    for alert in alerts:
        c.execute('''
            SELECT id FROM alerts 
            WHERE node_id = ? AND alert_type = ? AND timestamp > ?
        ''', (node_id, alert['type'], int(datetime.now().timestamp()) - 3600))
        
        if not c.fetchone():
            c.execute('''
                INSERT INTO alerts (node_id, timestamp, alert_type, message)
                VALUES (?, ?, ?, ?)
            ''', (node_id, int(datetime.now().timestamp()), alert['type'], alert['message']))
            
            send_whatsapp(alert['message'])
    
    conn.commit()
    conn.close()

def send_whatsapp(message):
    """Send WhatsApp alert"""
    if not twilio_client:
        print(f"WhatsApp (not configured): {message}")
        return
    try:
        twilio_client.messages.create(
            from_=TWILIO_WHATSAPP_NUMBER,
            to=MY_WHATSAPP_NUMBER,
            body=message
        )
        print(f"✓ WhatsApp sent: {message}")
    except Exception as e:
        print(f"✗ WhatsApp error: {e}")

# ============== GPX & CSV IMPORT ==============

def allowed_file(filename):
    return '.' in filename and filename.rsplit('.', 1)[1].lower() in ALLOWED_EXTENSIONS


def parse_gpx(filepath):
    tree = ET.parse(filepath)
    root = tree.getroot()

    ns = {'gpx': 'http://www.topografix.com/GPX/1/1'}

    waypoints = []
    wpts = root.findall('.//gpx:wpt', ns)

    for wpt in wpts:
        lat = float(wpt.get('lat'))
        lon = float(wpt.get('lon'))

        # ✅ Correct namespace-safe name extraction
        name_elem = wpt.find('gpx:name', ns)
        name = None
        if name_elem is not None and name_elem.text:
            name = name_elem.text.strip()
        # fallback only if truly missing
        if not name:
            name = f"WPT_{lat:.6f}_{lon:.6f}"
        desc_elem = wpt.find('gpx:desc', ns)
        description = desc_elem.text.strip() if desc_elem is not None and desc_elem.text else None
        waypoints.append({
            'name': name,
            'latitude': lat,
            'longitude': lon,
            'description': description
        })

    return waypoints

## helper - function

import re

def sanitize_group_name(name):
    if not name:
        return 'Ungrouped'

    # Trim
    name = name.strip()

    # Remove invalid characters
    name = re.sub(r'[^A-Za-z0-9\-\.\s]', '', name)

    # Collapse multiple spaces
    name = re.sub(r'\s+', ' ', name)

    return name or 'Ungrouped'


def import_gpx_to_database(waypoints, group_name):
    """Legacy function - kept for compatibility but no longer called directly"""
    pass


TRAP_NAME_PATTERN = re.compile(
    r'^[A-Za-z]{2,8}[\s\-\.]?\d+(\.\d+)?(-[A-Za-z0-9]+)?$'
)

def is_valid_trap_name(name):
    """Return True if name looks like a trap waypoint, not a camp/note."""
    if not name:
        return False
    return bool(TRAP_NAME_PATTERN.match(name.strip()))

def normalise_name(name):
    """Lowercase and strip spaces for fuzzy comparison."""
    return re.sub(r'\s+', '', name.strip().lower())

def haversine_metres(lat1, lon1, lat2, lon2):
    """Return distance in metres between two lat/lon points."""
    import math
    R = 6371000
    phi1, phi2 = math.radians(lat1), math.radians(lat2)
    dphi = math.radians(lat2 - lat1)
    dlam = math.radians(lon2 - lon1)
    a = math.sin(dphi/2)**2 + math.cos(phi1)*math.cos(phi2)*math.sin(dlam/2)**2
    return R * 2 * math.atan2(math.sqrt(a), math.sqrt(1-a))


def import_csv_events(filepath):
    """Import historic GoodNature CSV events (deduped + correct mapping)"""

    conn = sqlite3.connect('trap_network.db')
    c = conn.cursor()

    events_imported = 0

    with open(filepath, 'r') as f:
        reader = csv.DictReader(f)

        reader.fieldnames = [h.strip().replace('\ufeff', '') for h in reader.fieldnames]

        for row in reader:

            trap_name = row.get('Trap Name', '').strip()
            group_name = row.get('Group Name', 'Ungrouped').strip()

            raw_time = row.get('Kill Time (Pacific/Auckland)')

            ##event_type = row.get('Kill Type', 'KILL').strip()
            event_type = 'strike'

            temp = row.get('Temperature')

            # TIMESTAMP PARSING
            if raw_time:
                try:
                    event_time = int(datetime.fromisoformat(raw_time).timestamp())
                except:
                    try:
                        event_time = int(raw_time)
                    except:
                        event_time = int(datetime.now().timestamp())
            else:
                event_time = int(datetime.now().timestamp())

            # TEMP PARSE
            try:
                temperature = float(temp) if temp not in (None, '', 'NULL') else None
            except:
                temperature = None

            # DEDUPE
            c.execute('''
                SELECT 1 FROM trap_events
                WHERE trap_name = ?
                  AND event_time = ?
                LIMIT 1
            ''', (trap_name, event_time))

            if c.fetchone():
                continue

            # INSERT
            c.execute('''
                INSERT INTO trap_events (
                    trap_name,
                    group_name,
                    event_time,
                    event_type,
                    temperature
                )
                VALUES (?, ?, ?, ?, ?)
            ''', (
                trap_name,
                group_name,
                event_time,
                event_type,
                temperature
            ))

            events_imported += 1

    conn.commit()
    conn.close()

    return events_imported

# ============== API ENDPOINTS ==============

@app.route('/api/nodes')
@login_required
def get_nodes():
    conn = sqlite3.connect('trap_network.db')
    c = conn.cursor()

    # -------------------------
    # QUERY PARAMS (dashboard-style)
    # -------------------------
    page = int(request.args.get('page', 1))
    page_size = int(request.args.get('page_size', 25))
    offset = (page - 1) * page_size

    group_param = request.args.get('group', 'all')
    state_param = request.args.get('state', 'all')
    search_param = request.args.get('search', '').strip()

    sort_column = request.args.get('sort_column', 'name')
    sort_dir = request.args.get('sort_dir', 'asc')
    # Whitelist sortable columns to prevent SQL injection
    allowed_sort_columns = {'name', 'group_name', 'current_state', 'last_seen', 'last_synced', 'source', 'total_strikes', 'last_strike'}
    if sort_column not in allowed_sort_columns:
        sort_column = 'name'
    if sort_dir not in ('asc', 'desc'):
        sort_dir = 'asc'

    where_clauses = []
    params = []

    if group_param != 'all':
        # Support comma-separated multiple groups
        groups = [g.strip() for g in group_param.split(',') if g.strip()]
        if len(groups) == 1:
            where_clauses.append("group_name = ?")
            params.append(groups[0])
        elif len(groups) > 1:
            placeholders = ','.join('?' * len(groups))
            where_clauses.append(f"group_name IN ({placeholders})")
            params.extend(groups)

    if state_param != 'all':
        where_clauses.append("current_state = ?")
        params.append(state_param)

    if search_param:
        where_clauses.append("(name LIKE ? OR node_id LIKE ?)")
        params.append(f'%{search_param}%')
        params.append(f'%{search_param}%')

    where_sql = " AND ".join(where_clauses) if where_clauses else "1=1"

    # -------------------------
    # TOTAL NODES (for pagination)
    # -------------------------
    count_query = f'''
        SELECT COUNT(*)
        FROM nodes
        WHERE {where_sql}
    '''
    c.execute(count_query, params)
    total_nodes = c.fetchone()[0]

    # -------------------------
    # FETCH PAGINATED NODES
    # -------------------------
    query = f'''
        SELECT node_id, name, latitude, longitude,
               COALESCE(last_seen, last_synced) as last_seen,
               battery_level, current_state, source, group_name, long_name,
               total_strikes, last_synced,
               (SELECT MAX(event_time) FROM trap_events te
                WHERE te.trap_name = nodes.name AND te.event_type = 'strike') as last_strike
        FROM nodes
        WHERE {where_sql}
        ORDER BY {sort_column} {sort_dir}
        LIMIT ? OFFSET ?
    '''
    c.execute(query, (*params, page_size, offset))
    nodes = [
        {
            'node_id': row[0],
            'name': row[1] or row[0],
            'latitude': row[2],
            'longitude': row[3],
            'last_seen': row[4],
            'battery_level': row[5],
            'current_state': row[6],
            'source': row[7],
            'group_name': row[8],
            'long_name': row[9],
            'total_strikes': row[10],
            'last_synced': row[11],
            'last_strike': row[12]
        }
        for row in c.fetchall()
    ]

    conn.close()

    return jsonify({
        'nodes': nodes,
        'total_nodes': total_nodes,
        'page': page,
        'page_size': page_size,
        'search': search_param
    })

@app.route('/api/nodes_map')
@login_required
def get_nodes_map():
    conn = sqlite3.connect('trap_network.db')
    c = conn.cursor()
    c.execute('''
        SELECT node_id, name, latitude, longitude,
               COALESCE(last_seen, last_synced) as last_seen,
               battery_level, current_state, source,
               group_name, long_name, total_strikes, last_synced
        FROM nodes
        ORDER BY name
    ''')
    nodes = [
        {
            'node_id': row[0],
            'name': row[1] or row[0],
            'latitude': row[2],
            'longitude': row[3],
            'last_seen': row[4],
            'battery_level': row[5],
            'current_state': row[6],
            'source': row[7],
            'group_name': row[8],
            'long_name': row[9],
            'total_strikes': row[10],
            'last_synced': row[11]
        }
        for row in c.fetchall()
    ]
    conn.close()
    return jsonify(nodes)

@app.route('/api/dashboard_stats')
@login_required
def get_dashboard_stats():
    conn = sqlite3.connect('trap_network.db')
    c = conn.cursor()

    # -------------------------
    # QUERY PARAMS 
    # -------------------------
    range_param = request.args.get('range', '24h')
    group_param = request.args.get('group', 'all')
    event_types_param = request.args.get('event_types', 'strike')

    event_types = [
        e.strip()
        for e in event_types_param.split(',')
        if e.strip()
    ]
    page = int(request.args.get('page', 1))
    page_size = int(request.args.get('page_size', 25))
    event_types_param = request.args.get('event_types', 'strike')

    event_types = [
        e.strip()
        for e in event_types_param.split(',')
        if e.strip()
    ]

    now = int(datetime.now().timestamp())
    where_clauses = []
    params = []

    if range_param == 'latest':
        use_latest_mode = True
    else:
        use_latest_mode = False
        where_clauses = []
        params = []
    if range_param == '1h':
        start_time = now - 3600
        end_time = now
    elif range_param == '24h':
        start_time = now - 86400
        end_time = now
    elif range_param == '7d':
        start_time = now - 604800
        end_time = now
    elif range_param == '30d':
        start_time = now - 2592000
        end_time = now
    elif range_param == '12m':
        start_time = now - 31536000
        end_time = now
    elif range_param == 'custom':
        start_time = int(request.args.get('start', 0))
        end_time = int(request.args.get('end', now))
    else:  # all
        start_time = 0
        end_time = now

    placeholders = ','.join(['?'] * len(event_types)) 

    where_clauses = []
    params = []

    if group_param != 'all':
        where_clauses.append("group_name = ?")
        params.append(group_param)

    where_clauses.append(f"event_type IN ({placeholders})")
    params.extend(event_types)

    where_sql = " AND ".join(where_clauses) if where_clauses else "1=1"


    # Offset for Pagination
    offset = (page - 1) * page_size

    # -------------------------
    # Total traps (unchanged)
    # -------------------------
    c.execute('SELECT COUNT(*) FROM nodes')
    total_traps = c.fetchone()[0]

    # -------------------------
    # Active traps (unchanged)
    # -------------------------
    one_hour_ago = now - 3600
    c.execute('SELECT COUNT(*) FROM nodes WHERE last_seen > ?', (one_hour_ago,))
    active_traps = c.fetchone()[0]

    # -------------------------
    # Triggered traps (unchanged)
    # -------------------------
    c.execute("SELECT COUNT(*) FROM nodes WHERE current_state = 'TRIGGERED'")
    triggered_traps = c.fetchone()[0]

    # -------------------------
    # Events today (unchanged)
    # -------------------------
    today_start = int(datetime.now().replace(hour=0, minute=0, second=0).timestamp())
    c.execute('SELECT COUNT(*) FROM trap_events WHERE event_time > ?', (today_start,))
    events_today = c.fetchone()[0]

    # -------------------------
    # RECENT EVENTS (FILTERED + PAGINATED)
    # -------------------------

    # Total matching events (for pagination)
    if use_latest_mode:
        placeholders = ','.join(['?'] * len(event_types))

        query = f'''
        SELECT COUNT(*)
        FROM trap_events
        WHERE event_type IN ({placeholders})
        '''
        c.execute(query, event_types)

        total_events = min(50, c.fetchone()[0])
    else:
        placeholders = ','.join(['?'] * len(event_types))

        count_query = f'''
            SELECT COUNT(*) FROM trap_events
            WHERE {where_sql}
            AND event_type IN ({placeholders})
        '''
        c.execute(count_query, (*params, *event_types))
        total_events = c.fetchone()[0]

    # -------------------------
    # Fetch events
    # -------------------------
    if use_latest_mode:
        query = f'''
            SELECT
                trap_name,
                group_name,
                event_time,
                event_type,
                chirp_status,
                gas_status,
                lure_status
            FROM trap_events
            WHERE event_type IN ({placeholders})
            ORDER BY event_time DESC
            LIMIT 50
        '''
        c.execute(query, event_types)

        all_rows = c.fetchall()

        # Manual pagination on capped dataset
        rows = all_rows[offset:offset + page_size]

    else:
        query = f'''
            SELECT
                trap_name,
                group_name,
                event_time,
                event_type,
                chirp_status,
                gas_status,
                lure_status
            FROM trap_events
            WHERE {where_sql}
            AND event_type IN ({placeholders})
            ORDER BY event_time DESC
            LIMIT ? OFFSET ?
        '''
        c.execute(
            query,
            (*params, *event_types, page_size, offset)
        )
        rows = c.fetchall()


    # -------------------------
    # Build response
    # -------------------------
    recent_events = [
        {
            'trap_name': row[0],
            'group_name': row[1],
            'event_time': row[2],
            'event_type': row[3],
            'chirp_status': row[4],
            'gas_status': row[5],
            'lure_status': row[6]
        }
        for row in rows
    ]
    conn.close()

    return jsonify({
        'total_traps': total_traps,
        'active_traps': active_traps,
        'triggered_traps': triggered_traps,
        'events_today': events_today,
        'recent_events': recent_events,
        'total_events': total_events,
        'page': page,
        'page_size': page_size,
        'current_user': session.get('username'),
        'current_role': session.get('role')
    })

@app.route('/api/sync_meshtastic', methods=['POST'])
def api_sync_meshtastic():

    print("🔥 SYNC ENDPOINT HIT")

    result = sync_meshtastic_nodes()

    print(f"🔥 SYNC RESULT: {result}")

    return jsonify(result)

@app.route('/api/upload_gpx', methods=['POST'])
@login_required
def upload_gpx():
    """Upload and import GPX file"""
    if 'file' not in request.files:
        return jsonify({'error': 'No file provided'}), 400
    
    file = request.files['file']
    
    if file.filename == '' or not allowed_file(file.filename):
        return jsonify({'error': 'Invalid file'}), 400
    
    try:
        filename = secure_filename(file.filename)
        filepath = os.path.join(app.config['UPLOAD_FOLDER'], filename)
        file.save(filepath)
        
        waypoints = parse_gpx(filepath)
        raw_group_name = request.form.get('group_name', 'Ungrouped')
        group_name = sanitize_group_name(raw_group_name)
        nodes_imported, nodes_updated = import_gpx_to_database(waypoints, group_name)
        
        conn = sqlite3.connect('trap_network.db')
        c = conn.cursor()
        c.execute('''
            INSERT INTO gpx_imports (filename, import_date, nodes_imported, nodes_updated)
            VALUES (?, ?, ?, ?)
        ''', (filename, int(datetime.now().timestamp()), nodes_imported, nodes_updated))
        conn.commit()
        conn.close()
        
        os.remove(filepath)
        name = name[:50]
 
        return jsonify({
            'success': True,
            'message': f'Imported {nodes_imported} new nodes, updated {nodes_updated}',
            'nodes_imported': nodes_imported,
            'nodes_updated': nodes_updated
        })
        
    except Exception as e:
        return jsonify({'error': str(e)}), 500

@app.route('/api/analyse_gpx', methods=['POST'])
@admin_required
def analyse_gpx():
    """Phase 1 — parse GPX and return analysis report without writing to DB."""
    if 'file' not in request.files:
        return jsonify({'error': 'No file provided'}), 400
    file = request.files['file']
    if file.filename == '' or not allowed_file(file.filename):
        return jsonify({'error': 'Invalid file'}), 400

    try:
        filename = secure_filename(file.filename)
        filepath = os.path.join(app.config['UPLOAD_FOLDER'], filename)
        file.save(filepath)
        waypoints = parse_gpx(filepath)
        os.remove(filepath)

        db = sqlite3.connect('trap_network.db')
        db.row_factory = sqlite3.Row
        cursor = db.cursor()
        cursor.execute("SELECT node_id, name, latitude, longitude, trap_type, group_name FROM nodes")
        existing = cursor.fetchall()
        db.close()

        # Build lookup structures
        name_lookup = {}        # normalised_name -> node row
        for node in existing:
            key = normalise_name(node['name'])
            name_lookup[key] = dict(node)

        COLOCATION_METRES = 10

        updated       = []   # name matched existing node
        new_traps     = []   # no match at all
        collocated    = []   # close in distance but name mismatch
        skipped       = []   # failed whitelist
        not_in_gpx    = []   # existing nodes with no nearby GPX point

        # Track which existing nodes were matched
        matched_node_ids = set()

        for wpt in waypoints:
            name            = wpt['name']
            lat             = wpt['latitude']
            lon             = wpt['longitude']
            wpt_description = wpt.get('description')
            if not is_valid_trap_name(name):
                skipped.append({'name': name, 'lat': lat, 'lon': lon})
                continue

            # 1. Try name match (fuzzy)
            norm = normalise_name(name)
            if norm in name_lookup:
                node = name_lookup[norm]
                matched_node_ids.add(node['node_id'])
                dist = haversine_metres(lat, lon, node['latitude'] or 0, node['longitude'] or 0)
                updated.append({
                    'gpx_name':      name,
                    'matched_name':  node['name'],
                    'node_id':       node['node_id'],
                    'old_lat':       node['latitude'],
                    'old_lon':       node['longitude'],
                    'new_lat':       lat,
                    'new_lon':       lon,
                    'distance_m':    round(dist, 1),
                    'group_name':    node['group_name'],
                    'description':   wpt_description,
                })
                continue

            # 2. Try location match (co-located)
            closest = None
            closest_dist = COLOCATION_METRES + 1
            for node in existing:
                if node['latitude'] is None or node['longitude'] is None:
                    continue
                d = haversine_metres(lat, lon, node['latitude'], node['longitude'])
                if d <= COLOCATION_METRES and d < closest_dist:
                    closest_dist = d
                    closest = dict(node)

            if closest:
                matched_node_ids.add(closest['node_id'])
                collocated.append({
                    'gpx_name':      name,
                    'matched_name':  closest['name'],
                    'node_id':       closest['node_id'],
                    'lat':           lat,
                    'lon':           lon,
                    'distance_m':    round(closest_dist, 1),
                    'group_name':    closest['group_name'],
                    'description':   wpt_description,
                })
                
                continue

            # 3. No match — new trap
            new_traps.append({
                'gpx_name':    name,
                'lat':         lat,
                'lon':         lon,
                'description': wpt_description,
            })

        # 4. Existing nodes not found in GPX
        for node in existing:
            if node['node_id'] not in matched_node_ids:
                if node['latitude'] is not None and node['longitude'] is not None:
                    not_in_gpx.append({
                        'node_id':    node['node_id'],
                        'name':       node['name'],
                        'lat':        node['latitude'],
                        'lon':        node['longitude'],
                        'trap_type':  node['trap_type'],
                        'group_name': node['group_name'],
                    })

        return jsonify({
            'updated':    updated,
            'new_traps':  new_traps,
            'collocated': collocated,
            'skipped':    skipped,
            'not_in_gpx': not_in_gpx,
        })

    except Exception as e:
        return jsonify({'error': str(e)}), 500


@app.route('/api/import_gpx_confirmed', methods=['POST'])
@admin_required
def import_gpx_confirmed():
    """Phase 2 — commit admin-approved GPX import decisions to DB."""
    try:
        data = request.get_json()
        group_name   = data.get('group_name', 'Ungrouped')
        to_update    = data.get('to_update', [])      # [{node_id, new_lat, new_lon}]
        to_add       = data.get('to_add', [])          # [{gpx_name, lat, lon, trap_type}]
        collocated_add = data.get('collocated_add', []) # [{gpx_name, lat, lon, trap_type, group_name}]

        db = sqlite3.connect('trap_network.db')
        cursor = db.cursor()

        # Ensure group exists
        if group_name and group_name != 'Ungrouped':
            cursor.execute(
                "INSERT OR IGNORE INTO groups (name, description, color, created_date) VALUES (?, ?, '#3498db', ?)",
                (group_name, 'Created from GPX import', int(datetime.now().timestamp()))
            )

        updated_count = 0
        added_count   = 0

        # Update locations
        for item in to_update:
            cursor.execute("""
                UPDATE nodes SET latitude = ?, longitude = ?, source = 'gpx',
                description = COALESCE(?, description)
                WHERE node_id = ?
            """, (item['new_lat'], item['new_lon'], item.get('description'), item['node_id']))
            updated_count += 1

        # Add new traps
        for item in to_add:
            node_id = item['gpx_name'].strip()
            trap_type = item.get('trap_type', 'Good Nature A24')
            cursor.execute("""
                INSERT OR IGNORE INTO nodes
                    (node_id, name, latitude, longitude, group_name, trap_type, source, alert_enabled, description)
                VALUES (?, ?, ?, ?, ?, ?, 'gpx', 1, ?)
            """, (node_id, item['gpx_name'], item['lat'], item['lon'],
                  item.get('group_name', group_name), trap_type, item.get('description')))
            added_count += 1

        # Add co-located traps (admin chose to add as new)
        for item in collocated_add:
            node_id = item['gpx_name'].strip()
            trap_type = item.get('trap_type', 'Good Nature A24')
            cursor.execute("""
                INSERT OR IGNORE INTO nodes
                    (node_id, name, latitude, longitude, group_name, trap_type, source, alert_enabled, description)
                VALUES (?, ?, ?, ?, ?, ?, 'gpx', 1, ?)
            """, (node_id, item['gpx_name'], item['lat'], item['lon'],
                  item.get('group_name', group_name), trap_type, item.get('description')))
            added_count += 1

        db.commit()
        db.close()

        return jsonify({
            'status': 'ok',
            'message': f'{updated_count} trap locations updated, {added_count} new traps added.'
        })

    except Exception as e:
        return jsonify({'error': str(e)}), 500


# -------------------------
# EVENT TYPES
# -------------------------


@app.route('/api/event_types')
@login_required
def get_event_types():
    conn = sqlite3.connect('trap_network.db')
    c = conn.cursor()
    # Get event types that actually exist in trap_events,
    # joined to event_types table for descriptions where available
    c.execute('''
        SELECT DISTINCT te.event_type,
               et.event_description
        FROM trap_events te
        LEFT JOIN event_types et ON et.event_type = te.event_type
        WHERE te.event_type IS NOT NULL
        ORDER BY te.event_type
    ''')
    rows = c.fetchall()
    conn.close()
    return jsonify([
        {
            'event_type': row[0],
            'event_description': row[1] or ''
        }
        for row in rows
    ])


@app.route('/api/upload_field_events_csv', methods=['POST'])
@admin_required
def upload_field_events_csv():
    """Import trap_events from field trip CSV file.
    
    Expected CSV columns (case-insensitive, order flexible):
        trap_name, event_time, event_type, battery_level, notes,
        chirp_status, gas_status, lure_status, recorded_hits,
        serviced_by, wildlife_observations, trap_gn_notes
    
    group_name is looked up from the nodes table by matching nodes.name = trap_name.
    event_time accepts: DD/MM/YYYY, YYYY-MM-DD HH:MM:SS, YYYY-MM-DD
    """
    try:
        if 'file' not in request.files:
            return jsonify({'error': 'No file provided'}), 400
        file = request.files['file']
        if file.filename == '':
            return jsonify({'error': 'Empty filename'}), 400

        filepath = os.path.join('/tmp', secure_filename(file.filename))
        file.save(filepath)

        db = sqlite3.connect('trap_network.db')
        db.row_factory = sqlite3.Row
        cursor = db.cursor()

        # Build group_name lookup: nodes.name -> nodes.group_name
        cursor.execute("SELECT name, group_name FROM nodes")
        group_lookup = {row['name']: row['group_name'] for row in cursor.fetchall()}

        def parse_event_time(raw):
            """Parse date string to Unix timestamp. Tries multiple formats."""
            raw = str(raw).strip()
            formats = [
                '%d/%m/%Y %H:%M:%S',
                '%d/%m/%Y %H:%M',
                '%d/%m/%Y',
                '%Y-%m-%d %H:%M:%S',
                '%Y-%m-%d %H:%M',
                '%Y-%m-%d',
                '%d-%m-%Y',
                '%d-%b-%Y',
            ]
            for fmt in formats:
                try:
                    return int(datetime.strptime(raw, fmt).timestamp())
                except ValueError:
                    continue
            return None

        confirm = request.form.get('confirm_unmatched', 'false').lower() == 'true'

        imported = 0
        skipped = 0
        errors = []
        unmatched_traps = set()
        valid_rows = []

        with open(filepath, newline='', encoding='utf-8-sig') as f:
            reader = csv.DictReader(f)
            for row_num, row in enumerate(reader, start=2):
                norm = {k.strip().lower(): (v.strip() if v else None) for k, v in row.items()}

                trap_name = norm.get('trap_name', '').strip() or None
                if not trap_name:
                    ## Silently skip blank rows e.g. trailing Excel empty rows errors.append(f"Row {row_num}: missing trap_name, skipped")
                    skipped += 1
                    continue

                raw_time = norm.get('event_time') or norm.get('date') or norm.get('time')
                event_time = parse_event_time(raw_time) if raw_time else None
                if event_time is None:
                    errors.append(f"Row {row_num} ({trap_name}): unparseable event_time '{raw_time}', skipped")
                    skipped += 1
                    continue

                group_name = group_lookup.get(trap_name)
                if trap_name not in group_lookup:
                    unmatched_traps.add(trap_name)

                def val(key):
                    v = norm.get(key)
                    return v if v not in (None, '', 'null', 'NULL') else None

                def int_val(key):
                    v = val(key)
                    try:
                        return int(v) if v is not None else None
                    except (ValueError, TypeError):
                        return None

                valid_rows.append((
                    trap_name, group_name, event_time,
                    val('event_type') or 'Field Data',
                    int_val('battery_level'), val('notes'),
                    val('chirp_status'), val('gas_status'), val('lure_status'),
                    int_val('recorded_hits'), val('serviced_by'),
                    val('wildlife_observations'), val('trap_gn_notes'),
                ))

        # If there are unmatched traps and user hasn't confirmed, return warning
        if unmatched_traps and not confirm:
            db.close()
            os.remove(filepath)
            all_node_names = list(group_lookup.keys())
            suggestions = {}
            for name in unmatched_traps:
                matches = get_close_matches(name, all_node_names, n=3, cutoff=0.6)
                suggestions[name] = matches
            unmatched_count = len([r for r in valid_rows if r[0] in unmatched_traps])
            return jsonify({
                'status': 'unmatched',
                'message': f"{len(unmatched_traps)} trap name(s) not found in the traps table.",
                'unmatched_traps': sorted(unmatched_traps),
                'suggestions': suggestions,
                'matched_count': len(valid_rows) - unmatched_count,
                'unmatched_count': unmatched_count,
            }), 200

        now = int(datetime.now().timestamp())
        updated = 0

        # Insert or update valid rows — unmatched traps are always skipped
        for row_data in valid_rows:
            trap_name, group_name, event_time = row_data[0], row_data[1], row_data[2]

            # Skip unmatched traps entirely — never import events for non-existent traps
            if trap_name in unmatched_traps:
                skipped += 1
                continue

            event_type = row_data[3]

            # Check for duplicate: same trap_name + event_time + event_type
            cursor.execute("""
                SELECT id FROM trap_events
                WHERE trap_name = ? AND event_time = ? AND event_type = ?
            """, (trap_name, event_time, event_type))
            existing = cursor.fetchone()

            if existing:
                # Update existing record with any changed fields
                cursor.execute("""
                    UPDATE trap_events SET
                        group_name = ?, battery_level = ?, notes = ?,
                        chirp_status = ?, gas_status = ?, lure_status = ?,
                        recorded_hits = ?, serviced_by = ?,
                        wildlife_observations = ?, trap_gn_notes = ?,
                        import_date = ?
                    WHERE id = ?
                """, (
                    group_name, row_data[4], row_data[5],
                    row_data[6], row_data[7], row_data[8],
                    row_data[9], row_data[10],
                    row_data[11], row_data[12],
                    now, existing['id']
                ))
                updated += 1
            else:
                # New event — insert
                cursor.execute("""
                    INSERT INTO trap_events (
                        trap_name, group_name, event_time, event_type,
                        battery_level, notes, chirp_status, gas_status,
                        lure_status, recorded_hits, serviced_by,
                        wildlife_observations, trap_gn_notes, import_date
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """, (*row_data, now))
                imported += 1

        db.commit()
        db.close()
        os.remove(filepath)

        msg = f"Imported {imported} new events, {updated} existing events updated."
        if skipped:
            msg += f" {skipped} rows skipped (trap not in database)."
        if errors:
            msg += f" Parse errors: {len(errors)}."

        return jsonify({
            'status': 'ok',
            'message': msg,
            'imported': imported,
            'updated': updated,
            'skipped': skipped,
            'errors': errors[:10]
        })

    except Exception as e:
        return jsonify({'error': str(e)}), 500

@app.route('/api/upload_gn_summary_csv', methods=['POST'])
@admin_required
def upload_gn_summary_csv():
    """Import Good Nature Summary CSV (last 12 months export).

    Normalises headers by stripping bracketed suffixes e.g. '(Pacific/Auckland)'.
    If trap name matches nodes.name  -> UPDATE selected fields (not lat/lon).
    If trap name is new              -> INSERT new node row.

    The CSV's 'Total Kills' column is the Good Nature device's own self-reported
    lifetime activation count. It is written directly into nodes.total_strikes —
    total_strikes is the canonical activation count across the app (it replaced
    the old total_kills column) and is not exclusively derived from Meshtastic
    telemetry or local trap_events.

    Expected columns (case-insensitive, bracketed suffixes ignored):
        Group Name, Trap Name, Total Kills, Last Synced,
        Operating Rate Last 12 Months, Remaining Strikes,
        Date CO2 Replaced, Remaining Paste, Date Paste Replaced,
        Latitude, Longitude
    """
    try:
        if 'file' not in request.files:
            return jsonify({'error': 'No file provided'}), 400
        file = request.files['file']
        if file.filename == '':
            return jsonify({'error': 'Empty filename'}), 400

        filepath = os.path.join('/tmp', secure_filename(file.filename))
        file.save(filepath)

        import re

        def normalise_header(h):
            """Lowercase, strip bracketed content, collapse whitespace."""
            h = re.sub(r'\(.*?\)', '', h)   # remove (Pacific/Auckland) etc.
            return ' '.join(h.lower().split())

        def parse_gn_date(raw):
            """Parse DD/MM/YYYY or YYYY-MM-DD style dates to Unix timestamp."""
            if not raw:
                return None
            raw = str(raw).strip()
            for fmt in ('%d/%m/%Y', '%Y-%m-%d', '%d-%m-%Y', '%d-%b-%Y'):
                try:
                    return int(datetime.strptime(raw, fmt).timestamp())
                except ValueError:
                    continue
            return None

        def safe_real(v):
            try:
                return float(v) if v not in (None, '') else None
            except (ValueError, TypeError):
                return None

        def safe_int(v):
            try:
                return int(float(v)) if v not in (None, '') else None
            except (ValueError, TypeError):
                return None

        db = sqlite3.connect('trap_network.db')
        db.row_factory = sqlite3.Row
        cursor = db.cursor()

        # Build lookup of existing nodes by name.
        # Store both a normalised key (for matching) -> original name (for UPDATE WHERE clause)
        cursor.execute("SELECT name, node_id FROM nodes")
        existing_nodes = {}  # normalised_name -> original name in db
        existing_nodes_nospace = {}  # name with spaces removed -> original name in db
        for row in cursor.fetchall():
            original = row['name']
            normalised = original.strip().lower()
            existing_nodes[normalised] = original
            existing_nodes_nospace[normalised.replace(' ', '')] = original

        # Build lookup of existing groups (normalised name -> id)
        cursor.execute("SELECT id, name FROM groups")
        existing_groups = {row['name'].strip().lower(): row['id'] for row in cursor.fetchall()}

        # For now all GN summary imports belong to project 1 (Irisburn Valleys)
        # When multi-project UI is added, this will come from a user selection
        project_id = 1

        inserted = 0
        updated = 0
        skipped = 0
        errors = []

        def ensure_group(group_name):
            """Insert group if it doesn't exist. Returns nothing — side effect only."""
            if not group_name:
                return
            key = group_name.strip().lower()
            if key not in existing_groups:
                cursor.execute('''
                    INSERT OR IGNORE INTO groups (name, description, color, created_date, project_id)
                    VALUES (?, 'Auto-created from GN summary import', '#3498db', ?, ?)
                ''', (group_name.strip(), int(datetime.now().timestamp()), project_id))
                # Add to local cache so duplicate group names in same CSV don't re-insert
                existing_groups[key] = cursor.lastrowid
        
        with open(filepath, newline='', encoding='utf-8-sig') as f:
            sample = f.read(2048)
            f.seek(0)
            try:
                dialect = csv.Sniffer().sniff(sample)
            except csv.Error:
                dialect = csv.excel  # fallback to comma
            reader = csv.DictReader(f, dialect=dialect)

            # Re-map headers using normalised keys
            raw_headers = reader.fieldnames or []
            header_map = {normalise_header(h): h for h in raw_headers}

            def get_col(norm_row, normalised_key):
                original = header_map.get(normalised_key)
                if original is None:
                    return None
                v = norm_row.get(original)
                return v.strip() if v and v.strip() else None

            for row_num, row in enumerate(reader, start=2):
                # Skip blank rows
                if not any(v and v.strip() for v in row.values()):
                    continue

                trap_name = (get_col(row, 'trap name') or '').strip() or None
                if not trap_name:
                    skipped += 1
                    continue

                group_name   = get_col(row, 'group name')
                ensure_group(group_name)
                # 'Total Kills' in the GN summary export only covers the last
                # 12 months. It is used as a floor for nodes.total_strikes and
                # never as the total. Full history comes from trap_events.
                total_strikes = safe_int(get_col(row, 'total kills'))
                last_synced  = parse_gn_date(get_col(row, 'last synced'))
                op_rate      = safe_real(get_col(row, 'operating rate last 12 months'))
                rem_strikes  = safe_int(get_col(row, 'remaining strikes'))
                co2_date     = parse_gn_date(get_col(row, 'date co2 replaced'))
                rem_paste    = safe_int(get_col(row, 'remaining paste'))
                paste_date   = parse_gn_date(get_col(row, 'date paste replaced'))
                lat          = safe_real(get_col(row, 'latitude'))
                lon          = safe_real(get_col(row, 'longitude'))

                normalised_trap = trap_name.strip().lower()
                existing_db_name = (
                    existing_nodes.get(normalised_trap) or
                    existing_nodes_nospace.get(normalised_trap.replace(' ', ''))
                )

                if existing_db_name is not None:
                    cursor.execute("""
                        UPDATE nodes SET
                            group_name          = ?,
                            total_strikes       = MAX(COALESCE(total_strikes, 0), COALESCE(?, 0)),
                            last_synced         = ?,
                            operating_rate      = ?,
                            remaining_strikes   = ?,
                            date_co2_replaced   = ?,
                            remaining_paste     = ?,
                            date_paste_replaced = ?,
                            project_id          = ?,
                            source              = 'gn_summary'
                        WHERE name = ?
                    """, (
                        group_name, total_strikes, last_synced, op_rate,
                        rem_strikes, co2_date, rem_paste, paste_date,
                        project_id, existing_db_name
                    ))
                    updated += 1
                else:
                    # New trap — insert full row
                    node_id = trap_name  # consistent with existing pattern
                    app.logger.warning(f"INSERT new node: node_id={node_id!r}, name={trap_name!r}")
                    cursor.execute("""
                        INSERT INTO nodes (
                            node_id, name, latitude, longitude,
                            group_name, trap_type, alert_enabled, source,
                            total_strikes, last_synced, operating_rate,
                            remaining_strikes, date_co2_replaced,
                            remaining_paste, date_paste_replaced,
                            project_id
                        ) VALUES (?, ?, ?, ?, ?, ?, 1, 'gn_summary', ?, ?, ?, ?, ?, ?, ?, ?)
                    """, (
                        node_id, trap_name, lat, lon,
                        group_name, 'Good Nature A24',
                        total_strikes, last_synced, op_rate,
                        rem_strikes, co2_date, rem_paste, paste_date,
                        project_id
                    ))
                    inserted += 1

        # total_strikes only ever rises here, via MAX(stored, 12 month figure
        # from the CSV). It is intentionally NOT recalculated from trap_events,
        # since this import never touches trap_events and a recalculation would
        # give 0 for any trap with no local event history. The GN Kill Data
        # import is what recalculates totals from trap_events.
        db.commit()
        db.close()
        os.remove(filepath)
       
        msg = f"Done. {updated} traps updated, {inserted} new traps added."

        if skipped:
            msg += f" {skipped} rows skipped (no trap name)."
        if errors:
            msg += f" Errors: {errors[0]}"

        return jsonify({
            'status': 'ok',
            'message': msg,
            'updated': updated,
            'inserted': inserted,
            'skipped': skipped,
        })

    except Exception as e:
        return jsonify({'error': str(e)}), 500

@app.route('/api/export_field_events_csv', methods=['GET'])
@login_required
def export_field_events_csv():
    """Export trap_events to CSV.
    
    Query params:
        event_type  - filter by event_type (optional, '' = all)
        date_from   - start date YYYY-MM-DD (optional)
        date_to     - end date YYYY-MM-DD (optional)
    """
    try:
        event_type_filter = request.args.get('event_type', '').strip()
        date_from_str = request.args.get('date_from', '').strip()
        date_to_str = request.args.get('date_to', '').strip()

        db = sqlite3.connect('trap_network.db')
        db.row_factory = sqlite3.Row
        cursor = db.cursor()

        conditions = []
        params = []

        if event_type_filter:
            conditions.append("event_type = ?")
            params.append(event_type_filter)

        if date_from_str:
            try:
                ts_from = int(datetime.strptime(date_from_str, '%Y-%m-%d').timestamp())
                conditions.append("event_time >= ?")
                params.append(ts_from)
            except ValueError:
                pass

        if date_to_str:
            try:
                # end of day
                ts_to = int(datetime.strptime(date_to_str + ' 23:59:59', '%Y-%m-%d %H:%M:%S').timestamp())
                conditions.append("event_time <= ?")
                params.append(ts_to)
            except ValueError:
                pass

        where = ("WHERE " + " AND ".join(conditions)) if conditions else ""
        query = f"""
            SELECT
                te.id, te.trap_name, te.group_name, te.event_time,
                te.event_type, te.temperature, te.accel_x, te.accel_y, te.accel_z,
                te.magnitude, te.battery_level, te.notes, te.chirp_status,
                te.gas_status, te.lure_status, te.recorded_hits,
                te.serviced_by, te.wildlife_observations, te.trap_gn_notes
            FROM trap_events te
            {where}
            ORDER BY te.event_time DESC
        """
        cursor.execute(query, params)
        rows = cursor.fetchall()
        db.close()

        import io
        output = io.StringIO()
        writer = csv.writer(output)

        headers = [
            'id', 'trap_name', 'group_name', 'event_time',
            'event_type', 'temperature', 'accel_x', 'accel_y', 'accel_z',
            'magnitude', 'battery_level', 'notes', 'chirp_status',
            'gas_status', 'lure_status', 'recorded_hits',
            'serviced_by', 'wildlife_observations', 'trap_gn_notes'
        ]
        writer.writerow(headers)

        for row in rows:
            row_dict = dict(row)
            # Convert event_time unix timestamp -> readable
            if row_dict.get('event_time'):
                try:
                    row_dict['event_time'] = datetime.fromtimestamp(
                        row_dict['event_time']
                    ).strftime('%Y-%m-%d %H:%M:%S')
                except Exception:
                    pass
            writer.writerow([row_dict.get(h) for h in headers])

        output.seek(0)
        filename = f"trap_events_export_{datetime.now().strftime('%Y-%m-%d')}.csv"

        from flask import Response
        return Response(
            output.getvalue(),
            mimetype='text/csv',
            headers={'Content-Disposition': f'attachment; filename="{filename}"'}
        )

    except Exception as e:
        return jsonify({'error': str(e)}), 500



@app.route('/api/delete_nodes', methods=['POST'])
@admin_required
def delete_nodes():
    """Delete multiple nodes"""
    node_ids = request.json.get('node_ids', [])
    
    conn = sqlite3.connect('trap_network.db')
    c = conn.cursor()
    
    affected_names = set()
    for node_id in node_ids:
        # Get the trap name before deleting (trap_events uses name not node_id)
        c.execute('SELECT name FROM nodes WHERE node_id = ?', (node_id,))
        row = c.fetchone()
        trap_name = row[0] if row else node_id
        affected_names.add(trap_name)
        c.execute('DELETE FROM nodes WHERE node_id = ?', (node_id,))
        c.execute('DELETE FROM telemetry WHERE node_id = ?', (node_id,))
        c.execute('DELETE FROM alerts WHERE node_id = ?', (node_id,))
        c.execute('DELETE FROM trap_events WHERE trap_name = ?', (trap_name,))

    # Recalculate total_strikes for any surviving nodes that share
    # a name with a deleted node — avoids stale counts after duplicate deletion
    for name in affected_names:
        c.execute('''
            UPDATE nodes
            SET total_strikes = (
                SELECT COUNT(*) FROM trap_events te
                WHERE te.trap_name = nodes.name
                AND te.event_type = 'strike'
            )
            WHERE name = ?
        ''', (name,))

    conn.commit()
    conn.close()
    return jsonify({'success': True, 'deleted': len(node_ids)})

@app.route('/')
@login_required
def index():
    """Dashboard home"""
    return render_template('dashboard.html')

@app.route('/api/nodes/<path:node_id>', methods=['PUT'])
@admin_required
def update_node(node_id):
    data = request.json

    conn = sqlite3.connect('trap_network.db')
    c = conn.cursor()

    # Check if node exists
    c.execute('SELECT node_id FROM nodes WHERE node_id = ?', (node_id,))
    exists = c.fetchone()

    if exists:
        # Update existing node
        fields = []
        values = []

        if 'name' in data and data.get('name') is not None:
            fields.append('name = ?')
            values.append(data.get('name'))

        if 'latitude' in data and data.get('latitude') is not None:
            fields.append('latitude = ?')
            values.append(data.get('latitude'))

        if 'longitude' in data and data.get('longitude') is not None:
            fields.append('longitude = ?')
            values.append(data.get('longitude'))

        if 'group_name' in data and data.get('group_name') is not None:
            group_name = sanitize_group_name(data.get('group_name')) or 'Ungrouped'
            ensure_lookup_record(conn, 'trap_groups', group_name)
            fields.append('group_name = ?')
            values.append(group_name)

        if 'trap_type' in data and data.get('trap_type') is not None:
            trap_type = (data.get('trap_type') or '').strip() or 'Good Nature A24'
            ensure_lookup_record(conn, 'trap_types', trap_type)
            fields.append('trap_type = ?')
            values.append(trap_type)

        if fields:
            values.append(node_id)
            c.execute(f'''
                UPDATE nodes SET {', '.join(fields)}
                WHERE node_id = ?
            ''', values)
    else:
        # Create new node
        group_name = sanitize_group_name(data.get('group_name', 'Ungrouped')) or 'Ungrouped'
        trap_type = (data.get('trap_type') or '').strip() or 'Good Nature A24'

        ensure_lookup_record(conn, 'trap_groups', group_name)
        ensure_lookup_record(conn, 'trap_types', trap_type)

        c.execute('''
            INSERT INTO nodes (node_id, name, latitude, longitude, group_name, trap_type, source)
            VALUES (?, ?, ?, ?, ?, ?, 'manual')
        ''', (
            node_id,
            data.get('name'),
            data.get('latitude'),
            data.get('longitude'),
            group_name,
            trap_type
        ))

    conn.commit()
    conn.close()

    return jsonify({'success': True})

@app.route('/api/trap_groups', methods=['GET'])
@login_required
def get_trap_groups():
    conn = sqlite3.connect('trap_network.db')
    c = conn.cursor()
    c.execute('SELECT name FROM trap_groups ORDER BY name')
    groups = [row[0] for row in c.fetchall()]
    conn.close()
    return jsonify(groups)


@app.route('/api/trap_types', methods=['GET'])
@login_required
def get_trap_types():
    conn = sqlite3.connect('trap_network.db')
    c = conn.cursor()
    c.execute('SELECT name FROM trap_types ORDER BY name')
    trap_types = [row[0] for row in c.fetchall()]
    conn.close()
    return jsonify(trap_types)


@app.route('/api/groups', methods=['GET'])
@login_required
def get_groups():
    conn = sqlite3.connect('trap_network.db')
    c = conn.cursor()

    c.execute('''
        SELECT g.id, g.name, g.description, g.color,
               COUNT(n.node_id) as trap_count
        FROM groups g
        LEFT JOIN nodes n ON n.group_name = g.name
        GROUP BY g.id
    ''')

    groups = []
    for row in c.fetchall():
        groups.append({
            'id': row[0],
            'name': row[1],
            'description': row[2],
            'color': row[3],
            'trap_count': row[4]
        })

    conn.close()
    return jsonify(groups)


@app.route('/api/groups', methods=['POST'])
@login_required
def create_group():
    data = request.json

    raw_name = data.get('name')
    group_name = sanitize_group_name(raw_name)
    if not group_name:
        return jsonify({'error': 'Invalid group name'}), 400

    conn = sqlite3.connect('trap_network.db')
    c = conn.cursor()

    try:
        c.execute('''
            INSERT INTO groups (name, description, color)
            VALUES (?, ?, ?)
        ''', (
            group_name, 
            data.get('description'),
            data.get('color', '#3498db')
        ))
        conn.commit()
    except sqlite3.IntegrityError:
        return jsonify({'error': 'Group already exists'}), 400

    conn.close()
    return jsonify({'success': True})


@app.route('/api/groups/<int:group_id>', methods=['DELETE'])
@login_required
def delete_group(group_id):
    conn = sqlite3.connect('trap_network.db')
    c = conn.cursor()

    # Move traps to Ungrouped
    c.execute('SELECT name FROM groups WHERE id = ?', (group_id,))
    row = c.fetchone()
    if not row:
        return jsonify({'error': 'Group not found'}), 404

    group_name = row[0]

    if group_name == 'Ungrouped':
        return jsonify({'error': 'Cannot delete default group'}), 400

    c.execute('UPDATE nodes SET group_name = "Ungrouped" WHERE group_name = ?', (group_name,))
    c.execute('DELETE FROM groups WHERE id = ?', (group_id,))

    conn.commit()
    conn.close()

    return jsonify({'success': True})

## Assign Group (bulk)

@app.route('/api/nodes/assign_group', methods=['POST'])
@login_required
def assign_group():
    data = request.json

    node_ids = data.get('node_ids', [])

    group_name = data.get('group_name')
    raw_group_name = group_name
    group_name = sanitize_group_name(raw_group_name)
    if not group_name:
        return jsonify({'error': 'Invalid group name'}), 400

    conn = sqlite3.connect('trap_network.db')
    c = conn.cursor()

    # Ensure group exists
    c.execute('SELECT id FROM groups WHERE name = ?', (group_name,))
    exists = c.fetchone()

    if not exists:
        c.execute('''
            INSERT INTO groups (name, description, color)
            VALUES (?, ?, ?)
        ''', (group_name, 'Auto-created from bulk assignment', '#95a5a6'))

    for node_id in node_ids:
        c.execute('UPDATE nodes SET group_name = ? WHERE node_id = ?', (group_name, node_id))

    conn.commit()
    conn.close()

    return jsonify({'success': True})


@app.route('/api/trap_events/<trap_name>')
@login_required
def get_trap_events(trap_name):

    conn = sqlite3.connect('trap_network.db')
    c = conn.cursor()
    
    def norm(v):
        if v is None:
            return '-'
        v = str(v).strip().lower()
        if v in ['', 'none', 'null']:
            return '-'
        return v

    c.execute('''
        SELECT trap_name, group_name, event_time, event_type,
               temperature, accel_x, accel_y, accel_z, magnitude, battery_level,
               chirp_status, gas_status, lure_status, serviced_by
        FROM trap_events
        WHERE trap_name = ?
        ORDER BY event_time DESC
        LIMIT 200
    ''', (trap_name,))
    rows = c.fetchall()
    conn.close()
    return jsonify([
        {
            "trap_name": r[0],
            "group_name": r[1],
            "event_time": r[2],
            "event_type": r[3],
            "temperature": r[4],
            "accel_x": r[5],
            "accel_y": r[6],
            "accel_z": r[7],
            "magnitude": r[8],
            "battery_level": r[9],
            "chirp_status": norm(r[10]),
            "gas_status": norm(r[11]),
            "lure_status": norm(r[12]),
            "serviced_by": norm(r[13])
        }
        for r in rows
    ])


@app.route('/api/node_details/<path:node_id>')
@login_required
def get_node_details(node_id):
    conn = sqlite3.connect('trap_network.db')
    c = conn.cursor()
    c.execute('''
        SELECT node_id, name, trap_type, source, last_synced, description
        FROM nodes
        WHERE node_id = ?
    ''', (node_id,))
    row = c.fetchone()
    conn.close()
    if not row:
        return jsonify({'error': 'Node not found'}), 404
    return jsonify({
        'node_id': row[0],
        'name': row[1],
        'trap_type': row[2],
        'source': row[3],
        'last_synced': row[4],
        'description': row[5]
    })

@app.route('/api/trap_strikes_monthly/<trap_name>')
@login_required
def get_trap_strikes_monthly(trap_name):
    conn = sqlite3.connect('trap_network.db')
    c = conn.cursor()
    c.execute('''
        SELECT strftime('%Y-%m', datetime(event_time, 'unixepoch')) as period,
               COUNT(*)
        FROM trap_events
        WHERE trap_name = ?
        AND event_type = 'strike'
        GROUP BY period
        ORDER BY period
    ''', (trap_name,))
    rows = c.fetchall()
    conn.close()
    labels = []
    values = []
    for period, count in rows:
        dt = datetime.strptime(period, "%Y-%m")
        labels.append(dt.strftime("%b-%y"))
        values.append(count)
    return jsonify({'labels': labels, 'data': values})


@app.route('/api/analyse_seed_csv', methods=['POST'])
@login_required
def analyse_seed_csv():
    """Phase 1 — parse Seed Collection CSV and return the distinct
    MonitoringPlace values found, without writing to DB."""
    if 'file' not in request.files:
        return jsonify({'error': 'No file provided'}), 400
    file = request.files['file']
    if file.filename == '':
        return jsonify({'error': 'Empty filename'}), 400
    try:
        filepath = os.path.join('/tmp', secure_filename(file.filename))
        file.save(filepath)

        import re as _re

        def normalise_header(h):
            h = _re.sub(r'\(.*?\)', '', h)
            return ' '.join(h.lower().split())

        with open(filepath, newline='', encoding='utf-8-sig') as f:
            sample = f.read(2048)
            f.seek(0)
            try:
                dialect = csv.Sniffer().sniff(sample)
            except csv.Error:
                dialect = csv.excel
            reader = csv.DictReader(f, dialect=dialect)
            raw_headers = reader.fieldnames or []
            header_map = {normalise_header(h): h for h in raw_headers}
            place_col = header_map.get('monitoringplace') or header_map.get('monitoring place')
            if not place_col:
                os.remove(filepath)
                return jsonify({'error': "CSV is missing a 'MonitoringPlace' column"}), 400

            place_counts = {}
            for row in reader:
                place = (row.get(place_col) or '').strip()
                if not place:
                    continue
                place_counts[place] = place_counts.get(place, 0) + 1

        os.remove(filepath)
        places = [{'name': name, 'row_count': count} for name, count in sorted(place_counts.items())]
        return jsonify({'places': places})
    except Exception as e:
        return jsonify({'error': str(e)}), 500


@app.route('/api/import_seed_csv', methods=['POST'])
@login_required
def import_seed_csv():
    """Phase 2 — re-parse the Seed Collection CSV, filter to the chosen
    MonitoringPlace, and replace all existing seed_collection rows with it."""
    if 'file' not in request.files:
        return jsonify({'error': 'No file provided'}), 400
    file = request.files['file']
    monitoring_place = (request.form.get('monitoring_place') or '').strip()
    if file.filename == '':
        return jsonify({'error': 'Empty filename'}), 400
    if not monitoring_place:
        return jsonify({'error': 'No monitoring place selected'}), 400

    try:
        filepath = os.path.join('/tmp', secure_filename(file.filename))
        file.save(filepath)

        import re as _re

        def normalise_header(h):
            h = _re.sub(r'\(.*?\)', '', h)
            return ' '.join(h.lower().split())

        def parse_seed_date(raw):
            if not raw:
                return None
            raw = str(raw).strip()
            for fmt in ('%d/%m/%Y', '%Y-%m-%d', '%d-%m-%Y'):
                try:
                    return int(datetime.strptime(raw, fmt).timestamp())
                except ValueError:
                    continue
            return None

        def safe_int(v):
            try:
                return int(float(v)) if v not in (None, '') else None
            except (ValueError, TypeError):
                return None

        rows_to_insert = []
        # Bound imports to the project's own event timeline — only seed
        # collection rows falling between the first and last recorded
        # trap event are imported. If there are no events yet, no bound
        # is applied.
        conn = sqlite3.connect('trap_network.db')
        c = conn.cursor()
        c.execute('SELECT MIN(event_time), MAX(event_time) FROM trap_events')
        event_min, event_max = c.fetchone()
        conn.close()

        rows_to_insert = []
        skipped_out_of_range = 0
        with open(filepath, newline='', encoding='utf-8-sig') as f:
            sample = f.read(2048)
            f.seek(0)
            try:
                dialect = csv.Sniffer().sniff(sample)
            except csv.Error:
                dialect = csv.excel
            reader = csv.DictReader(f, dialect=dialect)
            raw_headers = reader.fieldnames or []
            header_map = {normalise_header(h): h for h in raw_headers}
            def get_col(row, key):
                original = header_map.get(key)
                return row.get(original) if original else None
            for row in reader:
                place = (get_col(row, 'monitoringplace') or get_col(row, 'monitoring place') or '').strip()
                if place.lower() != monitoring_place.lower():
                    continue
                date_collected = parse_seed_date(get_col(row, 'datecollected') or get_col(row, 'date collected'))
                if event_min is not None and date_collected is not None:
                    if date_collected < event_min or date_collected > event_max:
                        skipped_out_of_range += 1
                        continue
                species_name = (get_col(row, 'speciesname') or get_col(row, 'species name') or '').strip()
                average = safe_int(get_col(row, 'average'))
                cumsum_year = safe_int(get_col(row, 'cumsum_year') or get_col(row, 'cumsum year'))
                rows_to_insert.append((place, date_collected, species_name, average, cumsum_year))
        os.remove(filepath)
        if not rows_to_insert:
            msg = f"No rows found for monitoring place '{monitoring_place}'"
            if skipped_out_of_range:
                msg += f" within the project's event timeline ({skipped_out_of_range} row(s) fell outside it)"
            return jsonify({'error': msg}), 400
        conn = sqlite3.connect('trap_network.db')
        c = conn.cursor()
        # Only one monitoring place is stored at a time
        c.execute('DELETE FROM seed_collection')
        c.executemany('''
            INSERT INTO seed_collection (monitoring_place, date_collected, species_name, average, cumsum_year)
            VALUES (?, ?, ?, ?, ?)
        ''', rows_to_insert)
        conn.commit()
        conn.close()
        msg = f"Imported {len(rows_to_insert)} rows for '{monitoring_place}'."
        if skipped_out_of_range:
            msg += f" Skipped {skipped_out_of_range} row(s) outside the project's event timeline."
        return jsonify({
            'status': 'ok',
            'message': msg,
            'monitoring_place': monitoring_place,
            'imported': len(rows_to_insert),
            'skipped_out_of_range': skipped_out_of_range
        })
    except Exception as e:
        return jsonify({'error': str(e)}), 500


@app.route('/api/analytics/seed_data_monthly')
@login_required
def analytics_seed_data_monthly():
    conn = sqlite3.connect('trap_network.db')
    c = conn.cursor()
    from_ts = request.args.get('from_ts', None)
    to_ts = request.args.get('to_ts', None)
    range_param = request.args.get('range', 'all')
    now = int(datetime.now().timestamp())
    if range_param == 'custom' and from_ts and to_ts:
        start_time = int(from_ts)
        end_time = int(to_ts)
    elif range_param == 'all':
        start_time = 0
        end_time = now
    elif range_param.endswith('m'):
        start_time = now - (int(range_param[:-1]) * 30 * 86400)
        end_time = now
    elif range_param.endswith('y'):
        start_time = now - (int(range_param[:-1]) * 365 * 86400)
        end_time = now
    else:
        start_time = 0
        end_time = now
    # Get all distinct species in the imported dataset, excluding aggregate
    # totals (e.g. "All Beech") which are sums of individual species already
    # present — including them would double-count.
    c.execute("SELECT DISTINCT species_name FROM seed_collection ORDER BY species_name")
    all_species = [r[0] for r in c.fetchall() if r[0] and not r[0].strip().lower().startswith('all ')]

    c.execute('''
        SELECT strftime('%Y-%m', datetime(date_collected, 'unixepoch')) as period,
               species_name, SUM(average)
        FROM seed_collection
        WHERE date_collected >= ? AND date_collected <= ?
        AND species_name IS NOT NULL AND species_name != ''
        AND LOWER(species_name) NOT LIKE 'all %'
        GROUP BY period, species_name
        ORDER BY period
    ''', (start_time, end_time))

    rows = c.fetchall()
    c.execute('SELECT DISTINCT monitoring_place FROM seed_collection LIMIT 1')
    place_row = c.fetchone()
    conn.close()

    periods = {}
    for period, species, total in rows:
        if period not in periods:
            periods[period] = {s: 0 for s in all_species}
        periods[period][species] = total or 0

    sorted_periods = sorted(periods.keys())
    labels = []
    for period in sorted_periods:
        dt = datetime.strptime(period, "%Y-%m")
        labels.append(dt.strftime("%b-%y"))

    # Build one data array per species
    series = {}
    for species in all_species:
        series[species] = [periods[p].get(species, 0) for p in sorted_periods]

    return jsonify({
        'labels': labels,
        'series': series,
        'species': all_species,
        'monitoring_place': place_row[0] if place_row else None
    })

@app.route('/api/analytics/gas_status_monthly')
@login_required
def analytics_gas_status_monthly():
    conn = sqlite3.connect('trap_network.db')
    c = conn.cursor()
    from_ts = request.args.get('from_ts', None)
    to_ts = request.args.get('to_ts', None)
    range_param = request.args.get('range', 'all')
    now = int(datetime.now().timestamp())
    if range_param == 'custom' and from_ts and to_ts:
        start_time = int(from_ts)
        end_time = int(to_ts)
    elif range_param == 'all':
        start_time = 0
        end_time = now
    elif range_param.endswith('m'):
        start_time = now - (int(range_param[:-1]) * 30 * 86400)
        end_time = now
    elif range_param.endswith('y'):
        start_time = now - (int(range_param[:-1]) * 365 * 86400)
        end_time = now
    else:
        start_time = 0
        end_time = now

    c.execute('''
        SELECT strftime('%Y-%m', datetime(event_time, 'unixepoch')) as period,
               gas_status
        FROM trap_events
        WHERE event_type = 'Field Data'
        AND gas_status IS NOT NULL
        AND gas_status != ''
        AND event_time >= ? AND event_time <= ?
        ORDER BY period
    ''', (start_time, end_time))
    rows = c.fetchall()
    conn.close()

    def categorise(raw):
        if not raw:
            return None
        v = raw.strip().lower()
        if v in ('', '-', 'n/a', 'no trap'):
            return None
        if v in ('full', 'lots', 'lots remaining', 'lots remaining, bottle too tight to remove'):
            return 'Full'
        if v in ('half', 'half remaining', 'some', 'some remaining', 'most remaining'):
            return 'Half'
        if v == 'low':
            return 'Low'
        if v in ('empty',):
            return 'Empty'
        if v in ('canister missing', 'canister loose', 'faulty - locked on brass holder',
                 'gas leak, broken', 'not replaced'):
            return 'Issue'
        return None  # skip anything else unrecognised

    periods = {}
    for period, gas_status in rows:
        cat = categorise(gas_status)
        if cat is None:
            continue
        if period not in periods:
            periods[period] = {'Full': 0, 'Half': 0, 'Low': 0, 'Empty': 0, 'Issue': 0}
        periods[period][cat] += 1

    labels = []
    full = []
    half = []
    low = []
    empty = []
    issue = []
    for period in sorted(periods.keys()):
        dt = datetime.strptime(period, "%Y-%m")
        labels.append(dt.strftime("%b-%y"))
        full.append(periods[period]['Full'])
        half.append(periods[period]['Half'])
        low.append(periods[period]['Low'])
        empty.append(periods[period]['Empty'])
        issue.append(periods[period]['Issue'])

    return jsonify({
        'labels': labels,
        'full': full,
        'half': half,
        'low': low,
        'empty': empty,
        'issue': issue
    })


@app.route('/api/analytics/lure_status_monthly')
@login_required
def analytics_lure_status_monthly():
    conn = sqlite3.connect('trap_network.db')
    c = conn.cursor()
    from_ts = request.args.get('from_ts', None)
    to_ts = request.args.get('to_ts', None)
    range_param = request.args.get('range', 'all')
    now = int(datetime.now().timestamp())
    if range_param == 'custom' and from_ts and to_ts:
        start_time = int(from_ts)
        end_time = int(to_ts)
    elif range_param == 'all':
        start_time = 0
        end_time = now
    elif range_param.endswith('m'):
        start_time = now - (int(range_param[:-1]) * 30 * 86400)
        end_time = now
    elif range_param.endswith('y'):
        start_time = now - (int(range_param[:-1]) * 365 * 86400)
        end_time = now
    else:
        start_time = 0
        end_time = now

    c.execute('''
        SELECT strftime('%Y-%m', datetime(event_time, 'unixepoch')) as period,
               lure_status
        FROM trap_events
        WHERE event_type = 'Field Data'
        AND lure_status IS NOT NULL
        AND lure_status != ''
        AND event_time >= ? AND event_time <= ?
        ORDER BY period
    ''', (start_time, end_time))
    rows = c.fetchall()
    conn.close()

    def categorise(raw):
        if not raw:
            return None
        v = raw.strip().lower()
        if v in ('', '-', 'n/a', 'no trap', 'not replaced', 'sj removed faulty trap'):
            return None
        if v in ('full', 'full/faulty', 'full, 10c still on'):
            return 'Full'
        if v in ('half', 'half remaining', 'most remaining', 'some', 'some remaining'):
            return 'Half'
        if v in ('low', 'little remaining'):
            return 'Low'
        if v == 'empty':
            return 'Empty'
        if any(x in v for x in ('10c', '10 cent', '10 centes')):
            return '10c On'
        if any(x in v for x in ('blocked', 'congested', 'mouldy', 'chewed', 'faulty - stuck')):
            return 'Blocked'
        return None

    periods = {}
    for period, lure_status in rows:
        cat = categorise(lure_status)
        if cat is None:
            continue
        if period not in periods:
            periods[period] = {'Full': 0, 'Half': 0, 'Low': 0, 'Empty': 0, '10c On': 0, 'Blocked': 0}
        periods[period][cat] += 1

    labels = []
    full = []
    half = []
    low = []
    empty = []
    ten_c = []
    blocked = []
    for period in sorted(periods.keys()):
        dt = datetime.strptime(period, "%Y-%m")
        labels.append(dt.strftime("%b-%y"))
        full.append(periods[period]['Full'])
        half.append(periods[period]['Half'])
        low.append(periods[period]['Low'])
        empty.append(periods[period]['Empty'])
        ten_c.append(periods[period]['10c On'])
        blocked.append(periods[period]['Blocked'])

    return jsonify({
        'labels': labels,
        'full': full,
        'half': half,
        'low': low,
        'empty': empty,
        'ten_c': ten_c,
        'blocked': blocked
    })


###################
## Analytics     ##
###################

@app.route('/api/analytics/range_limits')
@login_required
def analytics_range_limits():
    conn = sqlite3.connect('trap_network.db')
    c = conn.cursor()

    c.execute('SELECT MIN(event_time), MAX(event_time) FROM trap_events')
    min_ts, max_ts = c.fetchone()

    conn.close()

    return jsonify({
        "min": min_ts,
        "max": max_ts
    })

## Analytics - Monthly

@app.route('/api/analytics/seasonal')
@login_required
def analytics_monthly():
    conn = sqlite3.connect('trap_network.db')
    c = conn.cursor()

    range_param = request.args.get('range', 'all')
    event_types_param = request.args.get('event_types', 'strike')

    event_types = [
        e.strip()
        for e in event_types_param.split(',')
        if e.strip()
    ]

    now = int(datetime.now().timestamp())

    from_ts = request.args.get('from_ts', None)
    to_ts = request.args.get('to_ts', None)

    if range_param == 'custom' and from_ts and to_ts:
        start_time = int(from_ts)
        end_time = int(to_ts)
    elif range_param == 'all':
        start_time = 0
        end_time = now
    elif range_param.endswith('m'):
        months = int(range_param[:-1])
        start_time = now - (months * 30 * 86400)
        end_time = now
    elif range_param.endswith('y'):
        years = int(range_param[:-1])
        start_time = now - (years * 365 * 86400)
        end_time = now
    else:
        start_time = 0
        end_time = now

    placeholders = ','.join(['?'] * len(event_types))
    query = f'''
        SELECT strftime('%Y', datetime(event_time, 'unixepoch')) as year,
               strftime('%m', datetime(event_time, 'unixepoch')) as month,
               COUNT(*)
        FROM trap_events
        WHERE event_time >= ? AND event_time <= ?
        AND event_type IN ({placeholders})
        GROUP BY year, month
        ORDER BY year, month
    '''
    c.execute(query, (start_time, end_time, *event_types))
    rows = c.fetchall()
    conn.close()

    month_labels = ['Jan','Feb','Mar','Apr','May','Jun','Jul','Aug','Sep','Oct','Nov','Dec']

    # Build per-year data
    years_data = {}
    for year, month, count in rows:
        if year not in years_data:
            years_data[year] = {f"{i:02}": 0 for i in range(1, 13)}
        years_data[year][month] = count

    sorted_years = sorted(years_data.keys())
    series = []
    for year in sorted_years:
        series.append({
            'year': year,
            'data': [years_data[year].get(f"{i:02}", 0) for i in range(1, 13)]
        })

    return jsonify({'labels': month_labels, 'series': series})

## Analytics - Hourly

@app.route('/api/analytics/hourly')
@login_required
def analytics_hourly():
    conn = sqlite3.connect('trap_network.db')
    c = conn.cursor()
    range_param = request.args.get('range', 'all')
    now = int(datetime.now().timestamp())
    event_types_param = request.args.get('event_types', 'strike')
    event_types = [
        e.strip()
        for e in event_types_param.split(',')
        if e.strip()
    ]

    from_ts = request.args.get('from_ts', None)
    to_ts = request.args.get('to_ts', None)
    if range_param == 'custom' and from_ts and to_ts:
        start_time = int(from_ts)
        end_time = int(to_ts)
    elif range_param == 'all':
        start_time = 0
        end_time = now
    elif range_param.endswith('m'):
        months = int(range_param[:-1])
        start_time = now - (months * 30 * 86400)
        end_time = now
    elif range_param.endswith('y'):
        years = int(range_param[:-1])
        start_time = now - (years * 365 * 86400)
        end_time = now
    else:
        start_time = 0
        end_time = now

    # Read timezone offset from settings
    c.execute("SELECT value FROM settings WHERE key = 'timezone'")
    row = c.fetchone()
    tz_name = row[0] if row else 'Pacific/Auckland'
    try:
        import zoneinfo
        tz = zoneinfo.ZoneInfo(tz_name)
        from datetime import timezone as dt_timezone
        offset_seconds = int(tz.utcoffset(datetime.now(dt_timezone.utc)).total_seconds())
    except Exception:
        offset_seconds = 12 * 3600  # fallback UTC+12

    placeholders = ','.join(['?'] * len(event_types))
    query = f'''
        SELECT strftime('%Y', datetime(event_time + ?, 'unixepoch')) as year,
               strftime('%H', datetime(event_time + ?, 'unixepoch')) as hour,
               COUNT(*)
        FROM trap_events
        WHERE event_time >= ? AND event_time <= ?
        AND event_type IN ({placeholders})
        GROUP BY year, hour
        ORDER BY year, hour
    '''
    c.execute(query, (offset_seconds, offset_seconds, start_time, end_time, *event_types))
    rows = c.fetchall()
    conn.close()

    years_data = {}
    for year, hour, count in rows:
        if year not in years_data:
            years_data[year] = {h: 0 for h in range(24)}
        years_data[year][int(hour)] = count

    sorted_years = sorted(years_data.keys())
    series = []
    for year in sorted_years:
        series.append({
            'year': year,
            'data': [years_data[year].get(h, 0) for h in range(24)]
        })

    return jsonify({'labels': list(range(24)), 'series': series})


@app.route('/api/analytics/events_timeline')
@login_required
def analytics_events_timeline():
    conn = sqlite3.connect('trap_network.db')
    c = conn.cursor()

    bucket = request.args.get('bucket', 'month')  # month | week

    range_param = request.args.get('range', 'all')
    event_types_param = request.args.get('event_types', 'strike')

    event_types = [
        e.strip()
        for e in event_types_param.split(',')
        if e.strip()
    ]

    now = int(datetime.now().timestamp())

    # -------------------------
    # DYNAMIC ANALYTICS RANGE AND EVENT TYPE
    # matches frontend dropdown
    # -------------------------

    from_ts = request.args.get('from_ts', None)
    to_ts = request.args.get('to_ts', None)

    if range_param == 'custom' and from_ts and to_ts:
        start_time = int(from_ts)
        end_time = int(to_ts)
    elif range_param == 'all':
        start_time = 0
        end_time = now
    elif range_param.endswith('m'):
        months = int(range_param[:-1])
        start_time = now - (months * 30 * 24 * 3600)
        end_time = now
    elif range_param.endswith('y'):
        years = int(range_param[:-1])
        start_time = now - (years * 365 * 24 * 3600)
        end_time = now
    else:
        # fallback safety
        start_time = 0
        end_time = now

    # BUILD SQL PLACEHOLDERS - SQLite does NOT allow:IN (?) You must generate:IN (?, ?, ?) dynamically.
    placeholders = ','.join(['?'] * len(event_types))

    if bucket == 'week':
        # ISO week format: YYYY-WW
        placeholders = ','.join(['?'] * len(event_types))
        query = f'''
            SELECT strftime('%Y', datetime(event_time, 'unixepoch')) || '-W' || strftime('%W', datetime(event_time, 'unixepoch')) as period,
                   COUNT(*)
            FROM trap_events
            WHERE event_time >= ? AND event_time <= ?
            AND event_type IN ({placeholders})
            GROUP BY period
            ORDER BY period
        '''

        c.execute(query, (start_time, end_time, *event_types))
        rows = c.fetchall()

    else:
        # Month format: Jan-24, Feb-24
        query = f'''
            SELECT strftime('%Y-%m', datetime(event_time, 'unixepoch')) as period,
                   COUNT(*)
            FROM trap_events
            WHERE event_time >= ? AND event_time <= ?
            AND event_type IN ({placeholders})
            GROUP BY period
            ORDER BY period
        '''

        c.execute(query, (start_time, end_time, *event_types))
        rows = c.fetchall()

    conn.close()

    labels = []
    values = []

    for period, count in rows:
        if bucket == 'month':
            # convert YYYY-MM → Jan-24
            dt = datetime.strptime(period, "%Y-%m")
            label = dt.strftime("%b-%y")
        else:
            label = period  # already YYYY-WW

        labels.append(label)
        values.append(count)

    return jsonify({
        'labels': labels,
        'data': values
    })

@app.route('/api/analytics/unique_traps_timeline')
@login_required
def analytics_unique_traps_timeline():
    conn = sqlite3.connect('trap_network.db')
    c = conn.cursor()

    range_param = request.args.get('range', 'all')
    event_types_param = request.args.get('event_types', 'strike')

    event_types = [
        e.strip()
        for e in event_types_param.split(',')
        if e.strip()
    ]
    now = int(datetime.now().timestamp())

    from_ts = request.args.get('from_ts', None)
    to_ts = request.args.get('to_ts', None)
    if range_param == 'custom' and from_ts and to_ts:
        start_time = int(from_ts)
        end_time = int(to_ts)
    elif range_param == 'all':
        start_time = 0
        end_time = now
    elif range_param.endswith('m'):
        months = int(range_param[:-1])
        start_time = now - (months * 30 * 86400)
        end_time = now
    elif range_param.endswith('y'):
        years = int(range_param[:-1])
        start_time = now - (years * 365 * 86400)
        end_time = now
    else:
        start_time = 0
        end_time = now
    placeholders = ','.join(['?'] * len(event_types))
    query = f'''
        SELECT strftime('%Y-%m', datetime(event_time, 'unixepoch')) as period,
               COUNT(DISTINCT trap_name)
        FROM trap_events
        WHERE event_time >= ? AND event_time <= ?
        AND event_type IN ({placeholders})
        GROUP BY period
        ORDER BY period
    '''

    c.execute(query, (start_time, end_time, *event_types))

    rows = c.fetchall()
    conn.close()

    labels = []
    values = []

    for period, count in rows:
        dt = datetime.strptime(period, "%Y-%m")
        labels.append(dt.strftime("%b-%y"))
        values.append(count)

    return jsonify({
        'labels': labels,
        'data': values
    })

@app.route('/api/analytics/most_active_traps')
@login_required
def analytics_most_active_traps():
    conn = sqlite3.connect('trap_network.db')
    c = conn.cursor()

    range_param = request.args.get('range', 'all')
    event_types_param = request.args.get('event_types', 'strike')

    event_types = [
        e.strip()
        for e in event_types_param.split(',')
        if e.strip()
    ]

    now = int(datetime.now().timestamp())

    from_ts = request.args.get('from_ts', None)
    to_ts = request.args.get('to_ts', None)
    if range_param == 'custom' and from_ts and to_ts:
        start_time = int(from_ts)
        end_time = int(to_ts)
    elif range_param == 'all':
        start_time = 0
        end_time = now
    elif range_param.endswith('m'):
        months = int(range_param[:-1])
        start_time = now - (months * 30 * 86400)
        end_time = now
    elif range_param.endswith('y'):
        years = int(range_param[:-1])
        start_time = now - (years * 365 * 86400)
        end_time = now
    else:
        start_time = 0
        end_time = now

    placeholders = ','.join(['?'] * len(event_types))
    query = f'''
        SELECT trap_name,
               COUNT(*) as event_count
        FROM trap_events
        WHERE event_time >= ? AND event_time <= ?
        AND event_type IN ({placeholders})
        GROUP BY trap_name
        ORDER BY event_count DESC
        LIMIT 25
    '''

    c.execute(query, (start_time, end_time, *event_types))

    rows = c.fetchall()
    conn.close()

    labels = [r[0] for r in rows]
    values = [r[1] for r in rows]

    return jsonify({
        'labels': labels,
        'data': values
    })

##################
## Get Settings ##
##################

@app.route('/api/settings', methods=['GET'])
@login_required
def get_settings():
    conn = sqlite3.connect('trap_network.db')
    c = conn.cursor()

    c.execute('SELECT key, value FROM settings')

    settings = {row[0]: row[1] for row in c.fetchall()}

    conn.close()
    return jsonify(settings)

## Update Settings

@app.route('/api/settings', methods=['POST'])
@login_required
def save_settings():
    data = request.json

    conn = sqlite3.connect('trap_network.db')
    c = conn.cursor()

    for key, value in data.items():
        c.execute('''
            INSERT INTO settings (key, value)
            VALUES (?, ?)
            ON CONFLICT(key) DO UPDATE SET value = excluded.value
        ''', (key, value))

    conn.commit()
    conn.close()

    return jsonify({'success': True})

## Get Current User

@app.route('/api/me')
@login_required
def me():
    return jsonify({
        'username': session.get('username'),
        'role': session.get('role', 'user')
    })

## Current User

@app.route('/api/user/me', methods=['GET'])
@login_required
def get_current_user():
    """Returns current user's profile with role and project assignments"""
    conn = sqlite3.connect('trap_network.db')
    c = conn.cursor()
    
    c.execute('SELECT id, username, role, email, email_verified, created_date FROM users WHERE id = ?', (session['user_id'],))
    user_row = c.fetchone()
    
    if not user_row:
        conn.close()
        return jsonify({'error': 'User not found'}), 404
    
    user = {
        'id': user_row[0],
        'username': user_row[1],
        'role': user_row[2],
        'email': user_row[3],
        'email_verified': bool(user_row[4]),
        'created_date': user_row[5]
    }
    
    # Get project assignments
    if user['role'] == 'superuser':
        # Superuser has access to all projects
        c.execute('SELECT id, name, description, created_date FROM projects')
        projects = [{'id': row[0], 'name': row[1], 'description': row[2], 'created_date': row[3]} 
                   for row in c.fetchall()]
        user['projects'] = projects
        user['accessible_projects'] = [p['id'] for p in projects]
    else:
        # Regular user or project_admin - get projects they're admin of or member of
        c.execute('''
            SELECT DISTINCT p.id, p.name, p.description, p.created_date
            FROM projects p
            LEFT JOIN project_admins pa ON p.id = pa.project_id AND pa.user_id = ?
            WHERE pa.user_id = ? OR p.created_by = ?
        ''', (session['user_id'], session['user_id'], session['user_id']))
        projects = [{'id': row[0], 'name': row[1], 'description': row[2], 'created_date': row[3]} 
                   for row in c.fetchall()]
        user['projects'] = projects
        user['accessible_projects'] = [p['id'] for p in projects]
    
    conn.close()
    return jsonify(user)

## Load Users

@app.route('/api/users', methods=['GET'])
@admin_required
def get_users():
    conn = sqlite3.connect('trap_network.db')
    c = conn.cursor()

    c.execute('SELECT id, username, role, created_date, email, status FROM users ORDER BY created_date DESC')
    users = []
    for row in c.fetchall():
        users.append({
            'id': row[0],
            'username': row[1],
            'role': row[2],
            'created_at': row[3],
            'email': row[4],
            'status': row[5] or 'active'
        })

    conn.close()
    return jsonify(users)

##Create User

@app.route('/api/users', methods=['POST'])
@superuser_required
def create_user():
    data = request.json

    conn = sqlite3.connect('trap_network.db')
    c = conn.cursor()

    try:
        c.execute('''
            INSERT INTO users (username, password_hash, role, email_verified, created_date)
            VALUES (?, ?, ?, ?, ?)
        ''', (
            data['username'],
            generate_password_hash(data['password']),
            data.get('role', 'user'),
            0,
            int(datetime.now().timestamp())
        ))
        conn.commit()
    except sqlite3.IntegrityError:
        return jsonify({'error': 'User exists'}), 400

    conn.close()
    return jsonify({'success': True})

## Edit Username

@app.route('/api/users/<username>', methods=['PUT'])
@admin_required
def update_user(username):
    data = request.json
    new_username = data.get('username', '').strip()
    new_email = data.get('email', '').strip().lower()
    new_password = data.get('password', '').strip()
    if not new_username:
        return jsonify({'error': 'Username is required'}), 400
    conn = sqlite3.connect('trap_network.db')
    c = conn.cursor()
    try:
        c.execute('UPDATE users SET username = ?, email = ? WHERE username = ?',
                  (new_username, new_email or None, username))
        conn.commit()
    except sqlite3.IntegrityError:
        conn.close()
        return jsonify({'error': 'Username already exists'}), 400
    if new_password:
        if len(new_password) < 8:
            conn.close()
            return jsonify({'error': 'Password must be at least 8 characters'}), 400
        c.execute('UPDATE users SET password_hash = ? WHERE username = ?',
                  (generate_password_hash(new_password), new_username))
        conn.commit()
    conn.close()
    return jsonify({'success': True})

## Edit Passwords - users self service

@app.route('/api/change_password', methods=['POST'])
@login_required
def change_password():
    data = request.json

    current_password = data.get('current_password')
    new_password = data.get('new_password')

    if not current_password or not new_password:
        return jsonify({'error': 'Missing fields'}), 400

    conn = sqlite3.connect('trap_network.db')
    c = conn.cursor()

    # Get current user
    c.execute('SELECT username, password_hash FROM users WHERE username = ?', (session.get('username'),))
    row = c.fetchone()

    if not row:
        return jsonify({'error': 'User not found'}), 404

    username, password_hash = row

    # Verify current password
    if not check_password_hash(password_hash, current_password):
        return jsonify({'error': 'Incorrect current password'}), 400

    # Update password
    new_hash = generate_password_hash(new_password)
    c.execute('UPDATE users SET password_hash = ? WHERE username = ?', (new_hash, username))
    conn.commit()
    conn.close()
    return jsonify({'success': True})

## - Change Role of User

@app.route('/api/users/<username>/role', methods=['PUT'])
@superuser_required
def update_user_role(username):
    data = request.json
    new_role = data.get('role')

    if new_role not in ['user', 'project_admin', 'superuser']:
        return jsonify({'error': 'Invalid role'}), 400

    conn = sqlite3.connect('trap_network.db')
    c = conn.cursor()

    # prevent self-demotion from superuser
    if username == session['username'] and new_role != 'superuser':
        conn.close()
        return jsonify({
            'error': 'Superusers cannot demote themselves'
        }), 400

    c.execute('UPDATE users SET role = ? WHERE username = ?', (new_role, username))

    conn.commit()
    conn.close()

    return jsonify({'success': True})

## - Change User passwords - admin only

@app.route('/api/users/<username>/password', methods=['PUT'])
@admin_required
def admin_set_password(username):
    data = request.json
    new_password = data.get('password')

    if not new_password:
        return jsonify({'error': 'Missing password'}), 400

    conn = sqlite3.connect('trap_network.db')
    c = conn.cursor()

    c.execute('SELECT 1 FROM users WHERE username = ?', (username,))
    if not c.fetchone():
        return jsonify({'error': 'User not found'}), 404

    new_hash = generate_password_hash(new_password)

    c.execute(
        'UPDATE users SET password_hash = ? WHERE username = ?',
        (new_hash, username)
    )

    conn.commit()
    conn.close()

    return jsonify({'success': True})

## Delete User - admin only

@app.route('/api/users/<int:user_id>', methods=['DELETE'])
@admin_required
def delete_user(user_id):
    conn = sqlite3.connect('trap_network.db')
    c = conn.cursor()

    c.execute('DELETE FROM users WHERE id = ?', (user_id,))
    conn.commit()
    conn.close()

    return jsonify({'success': True})

## Project Admin Management

@app.route('/api/projects/<int:project_id>/admins', methods=['GET'])
@login_required
def get_project_admins(project_id):
    """Get list of admins for a project"""
    conn = sqlite3.connect('trap_network.db')
    c = conn.cursor()
    
    # Check if user has permission to view this project's admins
    c.execute('SELECT role FROM users WHERE id = ?', (session['user_id'],))
    user_role = c.fetchone()[0]
    
    if user_role != 'superuser':
        c.execute('''
            SELECT id FROM project_admins 
            WHERE project_id = ? AND user_id = ?
        ''', (project_id, session['user_id']))
        if not c.fetchone():
            conn.close()
            return jsonify({'error': 'Access denied'}), 403
    
    c.execute('''
        SELECT u.id, u.username, u.email, pa.assigned_date
        FROM project_admins pa
        JOIN users u ON pa.user_id = u.id
        WHERE pa.project_id = ?
    ''', (project_id,))
    
    admins = [{'id': row[0], 'username': row[1], 'email': row[2], 'assigned_date': row[3]} 
              for row in c.fetchall()]
    conn.close()
    return jsonify(admins)

@app.route('/api/projects/<int:project_id>/admins', methods=['POST'])
@superuser_required
def add_project_admin(project_id):
    """Add a user as admin for a project"""
    data = request.json
    user_id = data.get('user_id')
    
    if not user_id:
        return jsonify({'error': 'Missing user_id'}), 400
    
    conn = sqlite3.connect('trap_network.db')
    c = conn.cursor()
    
    try:
        c.execute('''
            INSERT INTO project_admins (project_id, user_id, assigned_date)
            VALUES (?, ?, ?)
        ''', (project_id, user_id, int(datetime.now().timestamp())))
        conn.commit()
    except sqlite3.IntegrityError:
        conn.close()
        return jsonify({'error': 'User is already admin of this project'}), 400
    finally:
        conn.close()
    
    return jsonify({'success': True})

@app.route('/api/projects/<int:project_id>/admins/<int:user_id>', methods=['DELETE'])
@superuser_required
def remove_project_admin(project_id, user_id):
    """Remove a user as admin from a project"""
    conn = sqlite3.connect('trap_network.db')
    c = conn.cursor()
    
    c.execute('DELETE FROM project_admins WHERE project_id = ? AND user_id = ?', (project_id, user_id))
    conn.commit()
    conn.close()
    
    return jsonify({'success': True})

## Billing Management

@app.route('/api/billing/plans', methods=['GET'])
@login_required
def list_billing_plans():
    """List all available billing plans"""
    conn = sqlite3.connect('trap_network.db')
    c = conn.cursor()
    
    c.execute('SELECT id, name, slug, description, max_projects, max_users, max_traps, price_cents FROM billing_plans ORDER BY max_traps ASC')
    
    plans = []
    for row in c.fetchall():
        plans.append({
            'id': row[0],
            'name': row[1],
            'slug': row[2],
            'description': row[3],
            'max_projects': row[4],
            'max_users': row[5],
            'max_traps': row[6],
            'price_cents': row[7],
            'price_display': f'${row[7]/100:.2f}' if row[7] > 0 else 'Free'
        })
    
    conn.close()
    return jsonify(plans)

@app.route('/api/billing/plans', methods=['POST'])
@superuser_required
def create_billing_plan():
    """Create a new billing plan (superuser only)"""
    data = request.json
    
    required_fields = ['name', 'slug', 'max_projects', 'max_users', 'max_traps']
    if not all(field in data for field in required_fields):
        return jsonify({'error': 'Missing required fields'}), 400
    
    conn = sqlite3.connect('trap_network.db')
    c = conn.cursor()
    
    try:
        c.execute('''
            INSERT INTO billing_plans (name, slug, description, max_projects, max_users, max_traps, price_cents, created_date)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?)
        ''', (
            data['name'],
            data['slug'],
            data.get('description', ''),
            data['max_projects'],
            data['max_users'],
            data['max_traps'],
            data.get('price_cents', 0),
            int(datetime.now().timestamp())
        ))
        conn.commit()
        plan_id = c.lastrowid
    except sqlite3.IntegrityError as e:
        conn.close()
        return jsonify({'error': str(e)}), 400
    
    conn.close()
    return jsonify({'success': True, 'plan_id': plan_id})

@app.route('/api/projects/<int:project_id>/subscription', methods=['GET'])
@login_required
def get_project_subscription(project_id):
    """Get subscription details for a project"""
    conn = sqlite3.connect('trap_network.db')
    c = conn.cursor()
    
    # Get subscription and plan info
    c.execute('''
        SELECT s.id, s.status, s.start_date, s.renewal_date, 
               bp.name, bp.slug, bp.max_projects, bp.max_users, bp.max_traps, bp.price_cents
        FROM subscriptions s
        JOIN billing_plans bp ON s.billing_plan_id = bp.id
        WHERE s.project_id = ? AND s.status = 'active'
    ''', (project_id,))
    
    row = c.fetchone()
    conn.close()
    
    if not row:
        return jsonify({'error': 'No active subscription'}), 404
    
    return jsonify({
        'subscription_id': row[0],
        'status': row[1],
        'start_date': row[2],
        'renewal_date': row[3],
        'plan': {
            'name': row[4],
            'slug': row[5],
            'max_projects': row[6],
            'max_users': row[7],
            'max_traps': row[8],
            'price_cents': row[9],
            'price_display': f'${row[9]/100:.2f}' if row[9] > 0 else 'Free'
        }
    })

@app.route('/api/projects/<int:project_id>/feature-limits', methods=['GET'])
@login_required
def get_feature_limits_api(project_id):
    """Get current usage and limits for a project"""
    limits = get_feature_limits(project_id)
    return jsonify(limits)

## Upload CSV with Event Data

@app.route('/api/upload_csv', methods=['POST'])
@admin_required
def upload_csv():
    try:
        if 'file' not in request.files:
            return jsonify({'error': 'No file provided'}), 400
        file = request.files['file']
        if file.filename == '':
            return jsonify({'error': 'Empty filename'}), 400

        filepath = os.path.join('/tmp', secure_filename(file.filename))
        file.save(filepath)

        # Import kill events
        events_imported = import_csv_events(filepath)

        # Recalculate total_kills for all affected traps from trap_events table
        # (recalculate rather than increment to avoid double-counting on re-import)
        conn = sqlite3.connect('trap_network.db')
        c = conn.cursor()
        c.execute('''
            UPDATE nodes
            SET total_strikes = (
                SELECT COUNT(*)
                FROM trap_events te
                WHERE te.trap_name = nodes.name
                  AND te.event_type = 'strike'
            )
            WHERE nodes.name IN (
                SELECT DISTINCT trap_name
                FROM trap_events
                WHERE event_type = 'strike'
            )
        ''')
        conn.commit()
        conn.close()

        os.remove(filepath)

        return jsonify({
            'status': 'ok',
            'message': f'Imported {events_imported} kill events.'
        })

    except Exception as e:
        return jsonify({'error': str(e)}), 500


@app.route('/api/nodes_heatmap')
@login_required
def nodes_heatmap():
    """Return kill event locations and counts for heatmap.
    Query params:
        days  - integer number of days to look back (omit or 0 = all time)
    """
    days = request.args.get('days', '0')
    try:
        days = int(days)
    except ValueError:
        days = 0

    conn = sqlite3.connect('trap_network.db')
    c = conn.cursor()

    conditions = ["te.event_type = 'strike'", "n.latitude IS NOT NULL", "n.longitude IS NOT NULL"]
    params = []

    from_ts = request.args.get('from_ts', '')
    to_ts = request.args.get('to_ts', '')

    if from_ts and to_ts:
        # Specific window from slider
        try:
            conditions.append("te.event_time >= ?")
            params.append(int(from_ts))
            conditions.append("te.event_time <= ?")
            params.append(int(to_ts))
        except ValueError:
            pass
    elif days > 0:
        cutoff = int(datetime.now().timestamp()) - (days * 86400)
        conditions.append("te.event_time >= ?")
        params.append(cutoff)

    where = "WHERE " + " AND ".join(conditions)

    c.execute(f"""
        SELECT n.latitude, n.longitude, COUNT(*) as kill_count
        FROM trap_events te
        JOIN nodes n ON n.name = te.trap_name
        {where}
        GROUP BY n.latitude, n.longitude
    """, params)

    points = [{'lat': row[0], 'lon': row[1], 'count': row[2]} for row in c.fetchall()]
    conn.close()
    return jsonify(points)

# ============== MESHTASTIC INITIALIZATION ==============

from meshtastic.serial_interface import SerialInterface

def init_meshtastic():
    global mesh_interface

    try:
        print(f"🔌 Connecting to Meshtastic on {MESHTASTIC_PORT}...")

        mesh_interface = SerialInterface(MESHTASTIC_PORT)

        pub.subscribe(on_mesh_text_receive, "meshtastic.receive.text")

        print("✅ Meshtastic connected")
        return True

    except Exception as e:
        print(f"❌ Meshtastic connection failed: {e}")
        mesh_interface = None
        return False

# ============== MAIN ==============

if __name__ == '__main__':
    print("=" * 60)
    print("    Trap Network Gateway - Enhanced Edition")
    print("=" * 60)

    # Start Meshtastic in a resilient loop (background)
    import threading


    def meshtastic_loop():
        global mesh_interface

        while True:
            try:
                if mesh_interface is None:
                    print("🔄 Reconnecting Meshtastic...")
                    init_meshtastic()

                if mesh_interface is None:
                    time.sleep(10)
                    continue

                print(f"📡 Meshtastic OK - {len(mesh_interface.nodes or {})} nodes")
    
                time.sleep(30)

            except Exception as e:
                print(f"💥 Meshtastic loop error: {e}")
                mesh_interface = None
                time.sleep(5)

    threading.Thread(target=meshtastic_loop, daemon=True).start()

    print("\n🌐 Starting web server on http://0.0.0.0:5000")
    print("✓ Gateway running!\n")
    print("=== REGISTERED ROUTES ===")

    for rule in app.url_map.iter_rules():
        print(rule)

    socketio.run(app, host='0.0.0.0', port=5000, debug=False, allow_unsafe_werkzeug=True)



