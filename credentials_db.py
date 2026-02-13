import sqlite3

DB_PATH = "credentials.db"

def init_db():
    conn = sqlite3.connect(DB_PATH)
    c = conn.cursor()
    c.execute('''
        CREATE TABLE IF NOT EXISTS vm_credentials (
            slack_user_id TEXT,
            vm_name TEXT,
            username TEXT,
            password TEXT,
            PRIMARY KEY (slack_user_id, vm_name)
        )
    ''')
    conn.commit()
    conn.close()

def save_credentials(slack_user_id, vm_name, username, password):
    conn = sqlite3.connect(DB_PATH)
    c = conn.cursor()
    c.execute('''
        INSERT OR REPLACE INTO vm_credentials (slack_user_id, vm_name, username, password)
        VALUES (?, ?, ?, ?)
    ''', (slack_user_id, vm_name, username, password))
    conn.commit()
    conn.close()

def get_credentials(slack_user_id, vm_name):
    conn = sqlite3.connect(DB_PATH)
    c = conn.cursor()
    c.execute('''
        SELECT username, password FROM vm_credentials
        WHERE slack_user_id = ? AND vm_name = ?
    ''', (slack_user_id, vm_name))
    result = c.fetchone()
    conn.close()
    if result:
        return result
    return (None, None)

def delete_credentials(slack_user_id, vm_name):
    conn = sqlite3.connect(DB_PATH)
    c = conn.cursor()
    c.execute('''
        DELETE FROM vm_credentials WHERE slack_user_id = ? AND vm_name = ?
    ''', (slack_user_id, vm_name))
    conn.commit()
    conn.close()