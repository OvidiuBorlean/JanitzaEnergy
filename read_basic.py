import time
import sqlite3
import struct
from datetime import datetime
from pymodbus.client import ModbusTcpClient

# ================= CONFIGURARE =================
MODBUS_HOST = "192.168.1.50"    # IP-ul analizorului Janitza UMG 604-PRO
MODBUS_PORT = 502               # Portul standard Modbus TCP
UNIT_ID = 1                     # Adresa slave Modbus (implicit 1)

INTERVAL_MINUTES = 15           # Intervalul de citire (ex: 15 minute)
DB_FILE = "janitza_umg604.db"   # Numele fișierului bazei de date SQLite
# ===============================================

# Harta registrelor Modbus (IEEE 754 Float, 32-bit / 2 registre, Big Endian)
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


def init_db():
    """Creează tabela în SQLite cu timestamp detaliat ca primă coloană."""
    conn = sqlite3.connect(DB_FILE)
    cursor = conn.cursor()

    # Construim dinamic coloanele pe baza dicționarului REGISTERS
    columns_sql = ",\n        ".join([f"{col} REAL" for col in REGISTERS.keys()])
    
    create_table_query = f"""
    CREATE TABLE IF NOT EXISTS measurements (
        timestamp TEXT PRIMARY KEY,
        {columns_sql}
    )
    """
    cursor.execute(create_table_query)
    conn.commit()
    conn.close()


def registers_to_float(regs):
    """Convertește 2 registre 16-bit (Big Endian) în număr real (Float32)."""
    raw_bytes = struct.pack(">HH", regs[0], regs[1])
    return round(struct.unpack(">f", raw_bytes)[0], 4)


def read_janitza_data(client):
    """Citește toate registrele definite din UMG 604-PRO."""
    data = {}
    for name, address in REGISTERS.items():
        try:
            # Citim 2 registre de tip Holding (float32 = 4 bytes)
            result = client.read_holding_registers(address=address, count=2, slave=UNIT_ID)
            if not result.isError():
                data[name] = registers_to_float(result.registers)
            else:
                print(f"[EROARE] Nu s-a putut citi {name} (adresa {address})")
                data[name] = None
        except Exception as e:
            print(f"[EXCEPȚIE] {name} ({address}): {e}")
            data[name] = None
    return data


def save_to_db(timestamp_str, data):
    """Salvează măsurătorile în baza de date SQLite."""
    conn = sqlite3.connect(DB_FILE)
    cursor = conn.cursor()

    cols = ["timestamp"] + list(data.keys())
    placeholders = ", ".join(["?"] * len(cols))
    values = [timestamp_str] + list(data.values())

    insert_query = f"INSERT INTO measurements ({', '.join(cols)}) VALUES ({placeholders})"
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
            # Timestamp complet: ex. 2026-12-30T09:15:00.123456+02:00
            timestamp_str = datetime.now().astimezone().isoformat()

            if client.connect():
                print(f"[{timestamp_str}] Citire date...")
                measurements = read_janitza_data(client)
                save_to_db(timestamp_str, measurements)
                print(f"[{timestamp_str}] Date salvate cu succes (U1={measurements.get('u_l1_n')}V, P_tot={measurements.get('p_total')}W).")
                client.close()
            else:
                print(f"[{timestamp_str}] [EROARE] Nu s-a putut conecta la {MODBUS_HOST}:{MODBUS_PORT}")

            # Calculăm cât timp să dormim pentru a păstra intervalul exact
            elapsed = time.time() - start_time
            sleep_time = max(0, interval_sec - elapsed)
            time.sleep(sleep_time)

    except KeyboardInterrupt:
        print("\nOprire manuală de la tastatură.")
    finally:
        client.close()


if __name__ == "__main__":
    main()
