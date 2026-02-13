import paramiko

def get_all_commands(host, port, username, password):
    """
    Récupère toutes les commandes disponibles via compgen sur la VM.
    """
    try:
        ssh = paramiko.SSHClient()
        ssh.set_missing_host_key_policy(paramiko.AutoAddPolicy())
        ssh.connect(host, port=port, username=username, password=password)

        stdin, stdout, stderr = ssh.exec_command("compgen -c")
        commands = stdout.read().decode().splitlines()
        ssh.close()
        return list(set(commands))  
    except Exception as e:
        print("Erreur lors du chargement des commandes :", e)
        return []

def run_ssh_command(host, port, username, password, command, input_data=None):
    import paramiko
    try:
        ssh = paramiko.SSHClient()
        ssh.set_missing_host_key_policy(paramiko.AutoAddPolicy())
        ssh.connect(host, port=port, username=username, password=password)

        
        stdin, stdout, stderr = ssh.exec_command(command, get_pty=True)
        if input_data:
            stdin.write(input_data)
            stdin.flush()
        output = stdout.read().decode()
        error = stderr.read().decode()
        ssh.close()

        return output if not error else error

    except Exception as e:
        return f"Erreur SSH : {e}"