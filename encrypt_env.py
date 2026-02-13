from cryptography.fernet import Fernet
import os

# 1. Générer une clé (une fois) et l’afficher pour la récupérer
def generate_key():
    key = Fernet.generate_key()
    print("Clé de chiffrement (à garder secrète) :", key.decode())
    return key

# 2. Chiffrer le fichier .env avec cette clé
def encrypt_env_file(key):
    fernet = Fernet(key)
    with open('.env', 'rb') as file:
        original = file.read()

    encrypted = fernet.encrypt(original)

    with open('.env.enc', 'wb') as enc_file:
        enc_file.write(encrypted)
    print("Fichier .env chiffré en .env.enc")

if _name_ == "_main_":
    # 🔹 Si tu n'as pas encore de clé, génère-en une
    key = generate_key()  # va créer une clé valide Fernet de 32 bytes
    # key = b'hYAJ9rMI89bfr9VnqYY5hsBCDFyEIqIoJ5crJrKE89o='  # sinon tu peux utiliser une clé déjà générée

    encrypt_env_file(key)