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
HARMONIC_ORDERS = 40            # Numărul de armonici citite (H1 .. H40)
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

# Blocuri de armonici: eticheta din coloana `phase` -> adresa de start
# Fiecare bloc conține 40 valori Float32 = 80 registre consecutive
HARMONIC_BLOCKS = {
    "U_L1": 19200,  # Tensiune L1, ordin 1..40 [V]
    "U_L2": 19280,  # Tensiune L2, ordin 1..40 [V]
    "U_L3": 19360,  # Tensiune L3, ordin 1..40 [V]
    "I_L1": 19440,  # Curent L1, ordin 1..40 [A]
    "I_L2": 19520,  # Curent L2, ordin 1..40 [A]
    "I_L3": 19600,  # Curent L3, ordin 1..40 [A]
}


def init_db():
    """Creează tabelele `measurements` și `harmonics` cu cheie străină (Foreign Key)."""
    conn = sqlite3.connect(DB_FILE)
    cursor = conn.cursor()

    # Activăm suportul pentru constrângeri Foreign Key în SQLite
    cursor.execute("PRAGMA foreign_keys = ON;")

    # 1. Tabelul principal pentru măsurătorile scalare
    reg_cols = ",\n        ".join([f"{col} REAL" for col in REGISTERS.keys()])
    cursor.execute(f"""
    CREATE TABLE IF NOT EXISTS measurements (
        timestamp TEXT PRIMARY KEY,
        {reg_cols}
    )
    """)

    # 2. Tabelul dedicat pentru armonici (H1 .. H40)
    harm_cols = ",\n        ".join([f"H{i} REAL" for i in range(1, HARMONIC_ORDERS + 1)])
    cursor.execute(f"""
    CREATE TABLE IF NOT EXISTS harmonics (
        timestamp TEXT NOT NULL,
        phase TEXT NOT NULL,
        {harm_cols},
        PRIMARY KEY (timestamp, phase),
        FOREIGN KEY (timestamp) REFERENCES measurements(timestamp) ON DELETE CASCADE
    )
    """)

    conn.commit()
    conn.close()


def registers_to_float(regs):
    """Convertește 2 registre 16-bit (Big Endian) în număr real (Float32)."""
    raw_bytes = struct.pack(">HH", regs[0], regs[1])
    return round(struct.unpack(">f", raw_bytes)[0], 4)


def read_harmonic_block(client, start_address, count_harmonics=HARMONIC_ORDERS, unit_id=UNIT_ID):
    """Citește un bloc consecutiv de armonici Float32 (2 registre/armonică)."""
    total_regs = count_harmonics * 2
    result = client.read_holding_registers(
        address=start_address, count=total_regs, slave=unit_id
    )
    if result.isError():
        return None

    values = []
    regs = result.registers
    for order in range(1, count_harmonics + 1):
        idx = (order - 1) * 2
        raw_bytes = struct.pack(">HH", regs[idx], regs[idx + 1])
        val = round(struct.unpack(">f", raw_bytes)[0], 4)
        values.append(val)
    return values


def read_janitza_data(client):
    """Citește valorile scalare și blocurile de armonici."""
    scalars = {}
    harmonics = {}

    # 1. Citirea valorilor scalare
    for name, address in REGISTERS.items():
        try:
            result = client.read_holding_registers(
                address=address, count=2, slave=UNIT_ID
            )
            if not result.isError():
                scalars[name] = registers_to_float(result.registers)
            else:
                print(f"[EROARE] Nu s-a putut citi {name} (adresa {address})")
                scalars[name] = None
        except Exception as e:
            print(f"[EXCEPȚIE] {name} ({address}): {e}")
            scalars[name] = None

    # 2. Citirea blocurilor de armonici (câte o listă de 40 de float-uri per fază)
    for phase, start_addr in HARMONIC_BLOCKS.items():
        try:
            block = read_harmonic_block(client, start_addr)
            if block is not None:
                harmonics[phase] = block
            else:
                print(f"[EROARE] Nu s-a putut citi blocul de armonici {phase} (start {start_addr})")
                harmonics[phase] = None
        except Exception as e:
            print(f"[EXCEPȚIE] Armonici {phase} ({start_addr}): {e}")
            harmonics[phase] = None

    return scalars, harmonics


def save_to_db(timestamp_str, scalars, harmonics):
    """Salvează măsurătorile scalare și armonicile într-o singură tranzacție."""
    conn = sqlite3.connect(DB_FILE)
    cursor = conn.cursor()
    cursor.execute("PRAGMA foreign_keys = ON;")

    try:
        # 1. Inserare în `measurements`
        m_cols = ["timestamp"] + list(scalars.keys())
        m_placeholders = ", ".join(["?"] * len(m_cols))
        m_values = [timestamp_str] + list(scalars.values())
        cursor.execute(
            f"INSERT INTO measurements ({', '.join(m_cols)}) VALUES ({m_placeholders})",
            m_values,
        )

        # 2. Inserare în `harmonics` (câte un rând per fază: U_L1, U_L2, U_L3, I_L1, I_L2, I_L3)
        h_cols = ["timestamp", "phase"] + [f"H{i}" for i in range(1, HARMONIC_ORDERS + 1)]
        h_placeholders = ", ".join(["?"] * len(h_cols))
        insert_harm_sql = (
            f"INSERT INTO harmonics ({', '.join(h_cols)}) VALUES ({h_placeholders})"
        )

        for phase, values_list in harmonics.items():
            if values_list is not None:
                cursor.execute(insert_harm_sql, [timestamp_str, phase] + values_list)

        conn.commit()
    except Exception as e:
        conn.rollback()
        print(f"[EROARE DB] Salvarea a eșuat, tranzacție anulată: {e}")
    finally:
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
                scalars, harmonics = read_janitza_data(client)
                save_to_db(timestamp_str, scalars, harmonics)
                print(
                    f"[{timestamp_str}] Salvat cu succes "
                    f"(U1={scalars.get('u_l1_n')} V, "
                    f"P_tot={scalars.get('p_total')} W, "
                    f"Faze armonici salvate={sum(1 for v in harmonics.values() if v is not None)}/6)."
                )
                client.close()
            else:
                print(
                    f"[{timestamp_str}] [EROARE] Nu s-a putut conecta la "
                    f"{MODBUS_HOST}:{MODBUS_PORT}"
                )

            elapsed = time.time() - start_time
            sleep_time = max(0, interval_sec - elapsed)
            time.sleep(sleep_time)

    except KeyboardInterrupt:
        print("\nOprire manuală de la tastatură.")
    finally:
        client.close()


if __name__ == "__main__":
    main()


SELECT timestamp, phase, H1, H3, H5, H7
FROM harmonics
WHERE phase IN ('U_L1', 'U_L2', 'U_L3')
ORDER BY timestamp DESC;


SELECT m.timestamp, m.i_l1, m.thd_i_l1, h.H5 AS i_l1_h5
FROM measurements m
JOIN harmonics h ON m.timestamp = h.timestamp
WHERE h.phase = 'I_L1';


