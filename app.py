import os
import sqlite3
from flask import Flask, g, render_template, request, redirect, url_for, session, flash
from functools import wraps

app = Flask(__name__)
app.secret_key = os.environ.get('SECRET_KEY', 'dev-secret-change-me')
DATABASE = 'robo_feed.db'

# ⚙️ Helpers ################################
def get_db():
    if 'db' not in g:
        g.db = sqlite3.connect(DATABASE)
        g.db.row_factory = sqlite3.Row
    return g.db

@app.teardown_appcontext
def close_db(exception):
    db = g.pop('db', None)
    if db is not None:
        db.close()

def init_db():
    with app.app_context():
        db = get_db()
        db.executescript('''
            CREATE TABLE IF NOT EXISTS users (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                username TEXT UNIQUE NOT NULL,
                password_hash TEXT NOT NULL
            );
            CREATE TABLE IF NOT EXISTS posts (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                user_id INTEGER NOT NULL,
                content TEXT NOT NULL,
                media_url TEXT,
                created_at DATETIME DEFAULT CURRENT_TIMESTAMP,
                FOREIGN KEY(user_id) REFERENCES users(id)
            );
            CREATE TABLE IF NOT EXISTS comments (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                post_id INTEGER NOT NULL,
                user_id INTEGER NOT NULL,
                parent_id INTEGER DEFAULT NULL,
                content TEXT NOT NULL,
                created_at DATETIME DEFAULT CURRENT_TIMESTAMP,
                FOREIGN KEY(post_id) REFERENCES posts(id),
                FOREIGN KEY(user_id) REFERENCES users(id),
                FOREIGN KEY(parent_id) REFERENCES comments(id)
            );
            CREATE TABLE IF NOT EXISTS reactions (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                user_id INTEGER NOT NULL,
                post_id INTEGER NOT NULL,
                reaction_type TEXT NOT NULL DEFAULT 'like',
                UNIQUE(user_id, post_id, reaction_type),
                FOREIGN KEY(user_id) REFERENCES users(id),
                FOREIGN KEY(post_id) REFERENCES posts(id)
            );
        ''')
        db.commit()

# 🚫 Basic word-blocklist (banger tier)
BLOCKED_WORDS = ['spam', 'badword', 'hate']

def contains_blocked(text):
    lower = text.lower()
    return any(w in lower for w in BLOCKED_WORDS)

# 🔐 Auth helpers ###########################
@app.route('/register', methods=['GET', 'POST'])
def register():
    if request.method == 'POST':
        username = request.form['username'].strip()
        password = request.form['password']
        if not username or not password:
            flash('Username and password required.')
            return redirect(url_for('register'))
        db = get_db()
        if db.execute('SELECT id FROM users WHERE username = ?', (username,)).fetchone():
            flash('Username taken.')
            return redirect(url_for('register'))
        # plain text for hackathon demo; in prod would hash
        db.execute('INSERT INTO users (username, password_hash) VALUES (?, ?)', (username, password))
        db.commit()
        session['user_id'] = db.execute('SELECT id FROM users WHERE username = ?', (username,)).fetchone()['id']
        session['username'] = username
        return redirect(url_for('feed'))
    return render_template('register.html')

@app.route('/login', methods=['GET', 'POST'])
def login():
    if request.method == 'POST':
        username = request.form['username'].strip()
        password = request.form['password']
        db = get_db()
        user = db.execute('SELECT id, username FROM users WHERE username = ? AND password_hash = ?', (username, password)).fetchone()
        if user:
            session['user_id'] = user['id']
            session['username'] = user['username']
            return redirect(url_for('feed'))
        flash('Invalid credentials.')
    return render_template('login.html')

@app.route('/logout')
def logout():
    session.clear()
    return redirect(url_for('feed'))

def login_required(f):
    @wraps(f)
    def decorated_function(*args, **kwargs):
        if 'user_id' not in session:
            flash('Please log in.')
            return redirect(url_for('login'))
        return f(*args, **kwargs)
    return decorated_function

# 🏠 Feed ###################################
@app.route('/')
def feed():
    db = get_db()
    posts = db.execute('''
        SELECT p.id, p.content, p.media_url, p.created_at, u.username,
               (SELECT COUNT(*) FROM reactions r WHERE r.post_id = p.id) AS like_count,
               (SELECT COUNT(*) FROM comments c WHERE c.post_id = p.id) AS comment_count
        FROM posts p
        JOIN users u ON p.user_id = u.id
        ORDER BY p.created_at DESC
    ''').fetchall()
    return render_template('feed.html', posts=posts)

@app.route('/post/new', methods=['GET', 'POST'])
@login_required
def new_post():
    if request.method == 'POST':
        content = request.form['content'].strip()
        media_url = request.form.get('media_url', '').strip()
        if not content:
            flash('Content required.')
            return redirect(url_for('new_post'))
        if contains_blocked(content):
            flash('Post contains inappropriate language.')
            return redirect(url_for('new_post'))
        db = get_db()
        db.execute('INSERT INTO posts (user_id, content, media_url) VALUES (?, ?, ?)',
                   (session['user_id'], content, media_url if media_url else None))
        db.commit()
        return redirect(url_for('feed'))
    return render_template('new_post.html')

# 🔍 Post detail ############################
@app.route('/posts/<int:post_id>')
def post_detail(post_id):
    db = get_db()
    post = db.execute('''
        SELECT p.id, p.content, p.media_url, p.created_at, u.username
        FROM posts p
        JOIN users u ON p.user_id = u.id
        WHERE p.id = ?
    ''', (post_id,)).fetchone()
    if not post:
        flash('Post not found.')
        return redirect(url_for('feed'))
    comments = db.execute('''
        SELECT c.id, c.content, c.created_at, c.parent_id, u.username
        FROM comments c
        JOIN users u ON c.user_id = u.id
        WHERE c.post_id = ?
        ORDER BY c.created_at ASC
    ''', (post_id,)).fetchall()
    like_count = db.execute('SELECT COUNT(*) FROM reactions WHERE post_id = ?', (post_id,)).fetchone()[0]
    return render_template('post_detail.html', post=post, comments=comments, like_count=like_count)

@app.route('/posts/<int:post_id>/comment', methods=['POST'])
@login_required
def new_comment(post_id):
    content = request.form['content'].strip()
    parent_id = request.form.get('parent_id', None)
    if not content:
        flash('Comment cannot be empty.')
        return redirect(url_for('post_detail', post_id=post_id))
    if contains_blocked(content):
        flash('Comment contains inappropriate language.')
        return redirect(url_for('post_detail', post_id=post_id))
    db = get_db()
    db.execute('INSERT INTO comments (post_id, user_id, parent_id, content) VALUES (?, ?, ?, ?)',
               (post_id, session['user_id'], parent_id if parent_id else None, content))
    db.commit()
    return redirect(url_for('post_detail', post_id=post_id))

# ❤️ Reactions ##############################
@app.route('/posts/<int:post_id>/like', methods=['POST'])
@login_required
def like_post(post_id):
    db = get_db()
    existing = db.execute('SELECT id FROM reactions WHERE user_id = ? AND post_id = ? AND reaction_type = "like"',
                         (session['user_id'], post_id)).fetchone()
    if existing:
        db.execute('DELETE FROM reactions WHERE id = ?', (existing['id'],))
    else:
        db.execute('INSERT INTO reactions (user_id, post_id, reaction_type) VALUES (?, ?, "like")',
                   (session['user_id'], post_id))
    db.commit()
    return redirect(url_for('feed'))

if __name__ == '__main__':
    init_db()
    app.run(debug=True)
# hmm
