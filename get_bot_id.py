from slack_sdk import WebClient
from dotenv import load_dotenv
import os

# Charger les variables du .env
load_dotenv()

# Récupérer le token depuis le .env
SLACK_TOKEN = os.getenv("SLACK_BOT_TOKEN")

client = WebClient(token=SLACK_TOKEN)

# Appel à l'API pour tester l'authentification
response = client.auth_test()

print("Bot User ID :", response["user_id"])