import json
import sqlite3
import struct
import time
from datetime import datetime
from pymodbus.client import ModbusTcpClient

# ================= CONFIGURARE =================
MODBUS_HOST = "192.168.1.50"    # IP-ul analizorului Janitza UMG 604-PRO
MODBUS_PORT = 502               # Portul standard Modbus TCP
UNIT_ID = 1                     # Adresa slave Modbus (implicit 1)

INTERVAL_MINUTES = 15           # Intervalul de citire (ex: 15 minute)
DB_FILE = "janitza_umg604.db"   # Numele fișierului bazei de date SQLite
# ===============================================

# Harta registrelor Modbus scalare (IEEE 754 Float, 32-bit / 2 registre, Big Endian)
# Conform manualului Modbus Janitza UMG 604-PRO (adrese 0-indexed / offset)
REGISTERS = {
    # Tensiuni de fază (L-N) [V]
    "u_l1_n": 19000,
    "u_l2_n": 19002,
    "u_l3_n": 19004,
    # Tensiuni de linie (L-L) [V]
    "u_l1_l2": 19006,
    "u_l2_l3": 19008,
    "u_l3_l1": 19010,
    # Curenți [A]
    "i_l1": 19012,
    "i_l2": 19014,
    "i_l3": 19016,
    "i_sum": 19018,
    # Putere Activă [W]
    "p_l1": 19020,
    "p_l2": 19022,
    "p_l3": 19024,
    "p_total": 19026,
    # Putere Aparentă [VA]
    "s_l1": 19028,
    "s_l2": 19030,
    "s_l3": 19032,
    "s_total": 19034,
    # Putere Reactivă [var]
    "q_l1": 19036,
    "q_l2": 19038,
    "q_l3": 19040,
    "q_total": 19042,
    # Factor de putere (cos phi / lambda)
    "pf_l1": 19044,
    "pf_l2": 19046,
    "pf_l3": 19048,
    # Frecvență [Hz]
    "frequency": 19050,
    # Energie Activă [Wh]
    "ep_total": 19068,
    "ep_consumed": 19076,
    "ep_delivered": 19084,
    # Energie Reactivă [varh]
    "eq_total": 19092,
    # THD Tensiune [%]
    "thd_u_l1": 19110,
    "thd_u_l2": 19112,
    "thd_u_l3": 19114,
    # THD Curent [%]
    "thd_i_l1": 19116,
    "thd_i_l2": 19118,
    "thd_i_l3": 19120,
}

# Blocuri de armonici (câte 40 de valori Float32 = 80 de registre consecutive)
HARMONIC_BLOCKS = {
    "u_l1_harm": 19200,  # Tensiune L1, ordin 1..40 [V]
    "u_l2_harm": 19280,  # Tensiune L2, ordin 1..40 [V]
    "u_l3_harm": 19360,  # Tensiune L3, ordin 1..40 [V]
    "i_l1_harm": 19440,  # Curent L1, ordin 1..40 [A]
    "i_l2_harm": 19520,  # Curent L2, ordin 1..40 [A]
    "i_l3_harm": 19600,  # Curent L3, ordin 1..40 [A]
}


def init_db():
    """Creează tabela în SQLite cu timestamp detaliat ca primă coloană."""
    conn = sqlite3.connect(DB_FILE)
    cursor = conn.cursor()

    reg_cols = ",\n        ".join([f"{col} REAL" for col in REGISTERS.keys()])
    harm_cols = ",\n        ".join([f"{col} TEXT" for col in HARMONIC_BLOCKS.keys()])

    create_table_query = f"""
    CREATE TABLE IF NOT EXISTS measurements (
        timestamp TEXT PRIMARY KEY,
        {reg_cols},
        {harm_cols}
    )
    """
    cursor.execute(create_table_query)
    conn.commit()
    conn.close()


def registers_to_float(regs):
    """Convertește 2 registre 16-bit (Big Endian) în număr real (Float32)."""
    raw_bytes = struct.pack(">HH", regs[0], regs[1])
    return round(struct.unpack(">f", raw_bytes)[0], 4)


def read_harmonic_block(client, start_address, count_harmonics=40, unit_id=1):
    """Citește un bloc consecutiv de armonici Float32 (2 registre/armonică)."""
    total_regs = count_harmonics * 2
    result = client.read_holding_registers(
        address=start_address, count=total_regs, slave=unit_id
    )
    if result.isError():
        return None

    harmonics = {}
    regs = result.registers
    for order in range(1, count_harmonics + 1):
        idx = (order - 1) * 2
        raw_bytes = struct.pack(">HH", regs[idx], regs[idx + 1])
        val = round(struct.unpack(">f", raw_bytes)[0], 4)
        harmonics[f"H{order}"] = val
    return harmonics


def read_janitza_data(client):
    """Citește atât registrele scalare, cât și blocurile de armonici."""
    data = {}

    # 1. Citirea valorilor scalare
    for name, address in REGISTERS.items():
        try:
            result = client.read_holding_registers(
                address=address, count=2, slave=UNIT_ID
            )
            if not result.isError():
                data[name] = registers_to_float(result.registers)
            else:
                print(f"[EROARE] Nu s-a putut citi {name} (adresa {address})")
                data[name] = None
        except Exception as e:
            print(f"[EXCEPȚIE] {name} ({address}): {e}")
            data[name] = None

    # 2. Citirea blocurilor de armonici (salvate ca JSON string)
    for name, start_addr in HARMONIC_BLOCKS.items():
        try:
            block = read_harmonic_block(
                client, start_addr, count_harmonics=40, unit_id=UNIT_ID
            )
            if block is not None:
                data[name] = json.dumps(block)
            else:
                print(f"[EROARE] Nu s-a putut citi blocul {name} (start {start_addr})")
                data[name] = None
        except Exception as e:
            print(f"[EXCEPȚIE] {name} ({start_addr}): {e}")
            data[name] = None

    return data


def save_to_db(timestamp_str, data):
    """Salvează măsurătorile în baza de date SQLite."""
    conn = sqlite3.connect(DB_FILE)
    cursor = conn.cursor()

    cols = ["timestamp"] + list(data.keys())
    placeholders = ", ".join(["?"] * len(cols))
    values = [timestamp_str] + list(data.values())

    insert_query = (
        f"INSERT INTO measurements ({', '.join(cols)}) VALUES ({placeholders})"
    )
    cursor.execute(insert_query, values)
    conn.commit()
    conn.close()


def main():
    init_db()
    interval_sec = INTERVAL_MINUTES * 60
    print(f"Logger pornit. Interval: {INTERVAL_MINUTES} min ({interval_sec}s).")
    print(f"Baza de date: {DB_FILE} | Țintă: {MODBUS_HOST}:{MODBUS_PORT}\n")

    client = ModbusTcpClient(host=MODBUS_HOST, port=MODBUS_PORT, timeout=5)

    try:
        while True:
            start_time = time.time()
            # Timestamp complet ISO 8601 (cu microsecunde și fus orar)
            timestamp_str = datetime.now().astimezone().isoformat()

            if client.connect():
                print(f"[{timestamp_str}] Citire date și armonici...")
                measurements = read_janitza_data(client)
                save_to_db(timestamp_str, measurements)
                print(
                    f"[{timestamp_str}] Salvat cu succes "
                    f"(U1={measurements.get('u_l1_n')} V, "
                    f"P_tot={measurements.get('p_total')} W)."
                )
                client.close()
            else:
                print(
                    f"[{timestamp_str}] [EROARE] Nu s-a putut conecta la "
                    f"{MODBUS_HOST}:{MODBUS_PORT}"
                )

            # Așteptăm restul intervalului pentru a păstra cadența exactă
            elapsed = time.time() - start_time
            sleep_time = max(0, interval_sec - elapsed)
            time.sleep(sleep_time)

    except KeyboardInterrupt:
        print("\nOprire manuală de la tastatură.")
    finally:
        client.close()


if __name__ == "__main__":
    main()
