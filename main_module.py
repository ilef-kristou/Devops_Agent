# ==========================================================
# IMPORTS
# ==========================================================

from flask import Flask, request, jsonify, Response
import logging
import os
import requests
import threading
import time
from datetime import datetime
from dotenv import load_dotenv
import paramiko
import json
import re
import tempfile
from fpdf import FPDF

# Modules locaux
from ssh_module import run_ssh_command, get_all_commands
from vmware_discovery import get_active_vms_map
from credentials_db import init_db, save_credentials, get_credentials

# GROQ pour LLM
from groq import Groq

# Slack
from slack_sdk import WebClient
from slack_sdk.errors import SlackApiError

# ==========================================================
# INITIALISATIONS GLOBALES
# ==========================================================

init_db()
load_dotenv()

# Slack
slack_client = WebClient(token=os.getenv("SLACK_BOT_TOKEN"))
AUTHORIZED_EMAILS = {
    email.strip().lower()
    for email in os.getenv("AUTHORIZED_EMAILS", "").split(",")
    if email.strip()
}

# Nexus (pour packages Python)
NEXUS_URL = "http://192.168.159.140:8082/repository/all-public/"

# Variables globales
vm_map = get_active_vms_map()
ALL_COMMANDS = []
pending_installations = {}
user_action_logs = {}
processed_event_ids = set()
already_warned_users = set()

# ==========================================================
# CONFIGURATION GROQ
# ==========================================================

GROQ_MODEL = "moonshotai/kimi-k2-instruct-0905"
groq_client = None
try:
    api_key = os.getenv("GROQ_API_KEY")
    if api_key:
        groq_client = Groq(api_key=api_key)
        print(f"✅ Groq initialisé - Modèle : {GROQ_MODEL}")
    else:
        print("⚠️ GROQ_API_KEY manquant dans .env")
except Exception as e:
    print(f"❌ Erreur initialisation Groq : {e}")

# ==========================================================
# FLASK APP
# ==========================================================

app = Flask(__name__)

# ==========================================================
# UTILITAIRES
# ==========================================================

def send_slack_message(channel: str, text: str):
    """Envoie un message texte sur Slack"""
    try:
        resp = slack_client.chat_postMessage(channel=channel, text=text)
        if not resp["ok"]:
            print(f"Erreur Slack postMessage : {resp}")
    except Exception as e:
        print(f"Erreur send_slack_message : {e}")

def get_slack_user_email(user_id: str) -> str | None:
    """Récupère l'email Slack d'un utilisateur"""
    try:
        resp = slack_client.users_info(user=user_id)
        if resp["ok"]:
            profile = resp["user"]["profile"]
            return profile.get("email") or profile.get("real_name_normalized")
    except Exception as e:
        print(f"Erreur récupération email Slack : {e}")
    return None

def log_user_action(user_id: str, action_type: str, command: str | None = None,
                    output: str | None = None, details: str | None = None):
    """Enregistre une action utilisateur (pour la doc)"""
    if user_id not in user_action_logs:
        user_action_logs[user_id] = []
    user_action_logs[user_id].append({
        "type": action_type,
        "command": command,
        "output": output,
        "details": details,
        "timestamp": datetime.now().isoformat()
    })

def get_user_vm_credentials(user_id: str, vm_name: str | None = None):
    """Récupère les infos de connexion VM pour un utilisateur"""
    global vm_map
    if not vm_map:
        return None, None, None, None

    if vm_name is None:
        if not vm_map:
            return None, None, None, None
        vm_name, vm_ip = next(iter(vm_map.items()))
    else:
        vm_ip = vm_map.get(vm_name)
        if not vm_ip:
            return None, None, None, None

    username, password = get_credentials(user_id, vm_name)
    if not username or not password:
        return vm_name, vm_ip, None, None

    return vm_name, vm_ip, username, password

def safe_text(text: str) -> str:
    """Nettoie le texte pour PDF : remplace les caractères spéciaux par ASCII"""
    if not text:
        return ""

    replacements = {
        '\u2022': '-',      # • → tiret
        '\u2013': '-',      # – → tiret
        '\u2014': '--',     # — → double tiret
        '\u2018': "'",      # ‘ → apostrophe
        '\u2019': "'",      # ’ → apostrophe
        '\u201c': '"',      # “ → guillemet
        '\u201d': '"',      # ” → guillemet
        '…': '...',
        '●': '-',
    }
    for old, new in replacements.items():
        text = text.replace(old, new)

    return text.encode('ascii', errors='replace').decode('ascii')

def generate_documentation(user_id: str, vm_name: str, vm_ip: str, username: str) -> str:
    """Génère un PDF de l'historique des actions sans erreur FPDF"""
    actions = user_action_logs.get(user_id, [])
    print(f"[PDF] Début génération pour {user_id} - {len(actions)} actions")

    pdf = FPDF()
    pdf.add_page()

    # ─── Fonctions utilitaires ───────────────────────────────
    def add_wrapped_text(pdf_obj, text: str, style: str = "", font_size: int = 10, 
                         font_family: str = "Arial", max_width: int = 180):
        """Ajoute du texte avec wrapping automatique"""
        if not text:
            return
        
        pdf_obj.set_font(font_family, style, font_size)
        
        # Nettoyer le texte
        clean_text = safe_text(text)
        
        # Découper en lignes qui tiennent dans la largeur
        lines = []
        for line in clean_text.split('\n'):
            if pdf_obj.get_string_width(line) <= max_width:
                lines.append(line)
            else:
                # Découper la ligne longue
                words = line.split(' ')
                current_line = ""
                for word in words:
                    test_line = current_line + (" " if current_line else "") + word
                    if pdf_obj.get_string_width(test_line) <= max_width:
                        current_line = test_line
                    else:
                        if current_line:
                            lines.append(current_line)
                        # Si le mot seul est trop long, le couper
                        if pdf_obj.get_string_width(word) > max_width:
                            # Couper le mot caractère par caractère
                            part = ""
                            for char in word:
                                if pdf_obj.get_string_width(part + char) <= max_width:
                                    part += char
                                else:
                                    lines.append(part)
                                    part = char
                            if part:
                                current_line = part
                            else:
                                current_line = ""
                        else:
                            current_line = word
                if current_line:
                    lines.append(current_line)
        
        # Écrire chaque ligne
        for line in lines:
            pdf_obj.cell(0, 5, line, ln=1)

    # ─── Entête ─────────────────────────────────────────────
    pdf.set_font("Arial", "B", 16)
    pdf.cell(0, 12, safe_text(f"Documentation Technique - {user_id}"), ln=1, align="C")
    pdf.ln(12)

    pdf.set_font("Arial", "B", 12)
    pdf.cell(0, 10, safe_text(f"VM : {vm_name} ({vm_ip})"), ln=1)
    pdf.cell(0, 10, safe_text(f"Utilisateur : {username}"), ln=1)
    pdf.ln(12)

    # ─── Historique des actions ─────────────────────────────
    pdf.set_font("Arial", "B", 14)
    pdf.cell(0, 10, safe_text("Historique des actions"), ln=1)
    pdf.ln(8)

    if not actions:
        pdf.set_font("Arial", "I", 11)
        pdf.cell(0, 8, safe_text("Aucune action enregistrée pour le moment."), ln=1)
    else:
        for act in actions:
            ts = act.get("timestamp", "inconnu").replace("T", " ").split(".")[0]
            action_type = act.get('type', 'action').replace('_', ' ').title()

            # Titre de l'action
            pdf.set_font("Arial", "B", 11)
            pdf.cell(0, 8, safe_text(f"{action_type} - {ts}"), ln=1)

            # Commande
            if cmd := act.get("command"):
                pdf.set_font("Arial", "B", 10)
                pdf.cell(0, 6, safe_text("Commande :"), ln=1)
                add_wrapped_text(pdf, cmd, font_family="Courier", font_size=9)
                pdf.ln(2)

            # Output
            if out := act.get("output"):
                pdf.set_font("Arial", "B", 10)
                pdf.cell(0, 6, safe_text("Output :"), ln=1)
                
                # Limiter la taille de l'output
                out_lines = out.splitlines()
                if len(out_lines) > 50:
                    out = "\n".join(out_lines[:50]) + "\n... (output tronqué)"
                
                add_wrapped_text(pdf, out, font_family="Courier", font_size=9)
                pdf.ln(2)

            # Détails
            if det := act.get("details"):
                pdf.set_font("Arial", "B", 10)
                pdf.cell(0, 6, safe_text("Détails :"), ln=1)
                add_wrapped_text(pdf, det, font_size=10)
                pdf.ln(2)

            pdf.ln(5)

    # ─── Sauvegarde du PDF ───────────────────────────────────
    filename = f"doc_{user_id}_{datetime.now().strftime('%Y%m%d_%H%M%S')}.pdf"
    
    try:
        pdf.output(filename)
        print(f"[PDF] Succès : fichier créé → {filename}")
        return filename
    except Exception as e:
        print(f"[PDF] Erreur lors de la sauvegarde : {e}")
        # Tentative avec un nom de fichier alternatif
        alt_filename = f"doc_{user_id}_{datetime.now().strftime('%Y%m%d_%H%M%S')}.pdf"
        pdf.output(alt_filename)
        return alt_filename


def interpret_natural_text(natural_input: str) -> dict:
    """Convertit du texte naturel en commande shell via Groq"""
    if not groq_client:
        return {"command": "", "message": "Groq non disponible"}

    prompt = f"""
Tu es un assistant Linux fiable.
Réponds UNIQUEMENT avec un JSON valide, rien d'autre.

Format obligatoire :
{{
  "command": "la commande shell complète et sûre",
  "message": "courte explication / message pour l'utilisateur"
}}

Règles :
- Toujours produire une commande valide
- Utiliser des chemins absolus ou ~ quand pertinent
- Ne pas exécuter de code destructeur

Demande utilisateur : "{natural_input}"
"""

    try:
        resp = groq_client.chat.completions.create(
            model=GROQ_MODEL,
            messages=[{"role": "user", "content": prompt}],
            temperature=0.1,
            max_tokens=350,
            response_format={"type": "json_object"}
        )
        text = resp.choices[0].message.content.strip()
        text = re.sub(r'^```json\s*|\s*```$', '', text, flags=re.MULTILINE | re.IGNORECASE).strip()
        return json.loads(text)
    except Exception as e:
        print(f"Erreur Groq : {e}")
        return {"command": "", "message": f"Erreur : {str(e)}"}

def refresh_vm_map_periodically():
    global vm_map
    while True:
        try:
            new_map = get_active_vms_map()
            if new_map:
                vm_map = new_map
                print(f"VM map mis à jour : {vm_map}")
        except Exception as e:
            print(f"Erreur refresh VM map : {e}")
        time.sleep(300)

threading.Thread(target=refresh_vm_map_periodically, daemon=True).start()

# ==========================================================
# HANDLER PRINCIPAL SLACK
# ==========================================================

def handle_slack_message(user_id: str, channel_id: str, user_message: str):
    msg_lower = user_message.lower().strip()

    vm_name, vm_ip, username, password = get_user_vm_credentials(user_id)
    if not vm_ip or not username or not password:
        send_slack_message(channel_id, "❌ Identifiants ou VM manquants.\nUtilisez : `login NOM_VM UTILISATEUR MOT_DE_PASSE`")
        return

    # Génération documentation
    doc_triggers = {
        "générer documentation", "generer documentation", "genere documentation",
        "génère doc", "genere doc", "génère la documentation", "fais la doc",
        "rapport", "historique", "documentation", "mon historique"
    }

    if any(trigger in msg_lower for trigger in doc_triggers):
        try:
            pdf_path = generate_documentation(user_id, vm_name, vm_ip, username)
            if not os.path.exists(pdf_path):
                send_slack_message(channel_id, "❌ Erreur lors de la création du PDF.")
                return

            with open(pdf_path, "rb") as f:
                slack_client.files_upload_v2(
                    channel=channel_id,
                    file=f,
                    filename=os.path.basename(pdf_path),
                    title="Documentation Technique",
                    initial_comment="📄 Voici votre historique d'actions et commandes exécutées."
                )

            send_slack_message(channel_id, "✅ Documentation envoyée !")
            try:
                os.remove(pdf_path)
            except:
                pass

        except Exception as e:
            send_slack_message(channel_id, f"❌ Problème génération doc : {str(e)}")
        return

    # Login
    if msg_lower.startswith("login "):
        parts = user_message.strip().split()
        if len(parts) != 4:
            send_slack_message(channel_id, "Usage : `login NOM_VM UTILISATEUR MOT_DE_PASSE`")
            return
        _, vm_n, u, p = parts
        if vm_n not in vm_map:
            send_slack_message(channel_id, f"VM '{vm_n}' non trouvée.")
            return
        save_credentials(user_id, vm_n, u, p)
        send_slack_message(channel_id, f"✅ Connecté à {vm_n} avec {u}")
        return

    # ls ~
    if msg_lower in ["ls ~", "ls -la ~", "affiche repertoire courant", "contenu home"]:
        try:
            cmd = "ls -la ~"
            out = run_ssh_command(vm_ip, 22, username, password, cmd)
            log_user_action(user_id, "directory_listing", cmd, out)
            send_slack_message(channel_id, f"📂 Contenu de ~ :\n```\n{out}\n```")
        except Exception as e:
            send_slack_message(channel_id, f"❌ Erreur : {e}")
        return

    # Fallback Groq
    result = interpret_natural_text(user_message)
    cmd = result.get("command", "").strip()

    if cmd:
        try:
            output = run_ssh_command(vm_ip, 22, username, password, cmd)
            log_user_action(user_id, "ai_generated_command", cmd, output)
            msg = f"💻 **{cmd}**\n\n{result.get('message', '')}\n\n```\n{output}\n```"
            send_slack_message(channel_id, msg)
        except Exception as e:
            send_slack_message(channel_id, f"❌ Échec exécution : {e}")
    else:
        send_slack_message(channel_id, result.get("message", "Je n'ai pas compris la demande."))

# ==========================================================
# ROUTES FLASK
# ==========================================================

@app.route('/slack/events', methods=['POST'])
def slack_events():
    data = request.json
    if not data:
        return Response(status=200)

    if data.get("type") == "url_verification":
        return jsonify({"challenge": data["challenge"]})

    event = data.get("event", {})
    if not event:
        return Response(status=200)

    event_id = data.get("event_id")
    if event_id in processed_event_ids:
        return Response(status=200)
    processed_event_ids.add(event_id)

    user_id = event.get("user")
    channel_id = event.get("channel")
    bot_id = os.getenv("SLACK_BOT_USER_ID")

    if not user_id or not channel_id or event.get("bot_id") or user_id == bot_id:
        return Response(status=200)

    email = get_slack_user_email(user_id)
    if not email or email.lower() not in AUTHORIZED_EMAILS:
        if user_id not in already_warned_users:
            send_slack_message(channel_id, "⛔ Accès non autorisé.")
            already_warned_users.add(user_id)
        return Response(status=200)

    text = event.get("text", "").strip()
    if text:
        handle_slack_message(user_id, channel_id, text)

    return Response(status=200)

@app.route('/command', methods=['POST'])
def execute_command():
    data = request.json or {}
    user_input = data.get("command")
    user_id = data.get("user_id")

    if not user_input or not user_id:
        return jsonify({"error": "command et user_id requis"}), 400

    result = interpret_natural_text(user_input)
    cmd = result.get("command", "")

    if not cmd:
        return jsonify({"error": "Aucune commande générée"}), 400

    vm_name, vm_ip, username, password = get_user_vm_credentials(user_id)
    if not password:
        return jsonify({"error": "Identifiants manquants"}), 401

    try:
        output = run_ssh_command(vm_ip, 22, username, password, cmd)
        log_user_action(user_id, "api_command", cmd, output)
        return jsonify({
            "status": "ok",
            "command": cmd,
            "output": output,
            "message": result.get("message", "Exécutée")
        })
    except Exception as e:
        return jsonify({"error": str(e)}), 500

# ==========================================================
# LANCEMENT
# ==========================================================

if __name__ == '__main__':
    print("Démarrage Flask bot Slack + Groq + SSH...")
    app.run(host='0.0.0.0', port=5000, debug=False)