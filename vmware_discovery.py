import subprocess

VMRUN_PATH = r"C:\Program Files (x86)\VMware\VMware Workstation\vmrun.exe"

def list_running_vms():
    try:
        result = subprocess.run([VMRUN_PATH, "list"], capture_output=True, text=True, check=True)
        lines = result.stdout.strip().splitlines()
        vm_paths = lines[1:]  
        return vm_paths
    except Exception as e:
        print(f"Erreur vmrun list: {e}")
        return []

def get_vm_ip(vm_path):
    try:
        result = subprocess.run([VMRUN_PATH, "-T", "ws", "getGuestIPAddress", vm_path], capture_output=True, text=True, check=True)
        ip = result.stdout.strip()
        return ip
    except Exception as e:
        print(f"Erreur getGuestIPAddress pour {vm_path}: {e}")
        return None

def get_active_vms_map():
    vms = {}
    vm_paths = list_running_vms()
    for vm_path in vm_paths:
        ip = get_vm_ip(vm_path)
        if ip:
            vm_name = vm_path.split("\\")[-1].replace(".vmx", "")  
            vms[vm_name] = ip
            print(f"✅ VM détectée : {vm_name} → {ip}")
    return vms

def print_vm_target(vm_name, vm_map):
    vm_ip = vm_map.get(vm_name)
    if vm_ip:
        print(f"Cible demandée: '{vm_name}' → IP associée: {vm_ip}")
    else:
        print(f"Erreur: VM '{vm_name}' non trouvée dans la map des VMs actives")
    return vm_ip