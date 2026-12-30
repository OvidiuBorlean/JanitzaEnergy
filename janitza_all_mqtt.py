import json
import struct
import time
from datetime import datetime, timezone
import paho.mqtt.publish as publish
from pymodbus.client import ModbusTcpClient
from influxdb_client import InfluxDBClient, Point, WritePrecision
from influxdb_client.client.write_api import SYNCHRONOUS

# ================= CONFIGURARE MODBUS =================
MODBUS_HOST = "192.168.1.50"    # IP-ul analizorului Janitza UMG 604-PRO
MODBUS_PORT = 502               # Portul standard Modbus TCP
UNIT_ID = 1                     # Adresa slave Modbus (implicit 1)
DEVICE_TAG = "UMG604_TABLOU_1"  # Tag pentru identificarea analizorului

INTERVAL_SECONDS = 15           # Intervalul de citire (ex: 15s sau 900s pentru 15 min)
HARMONIC_ORDERS = 40            # Numărul de armonici citite (H1 .. H40)

# Adrese Modbus pentru ieșirile digitale / relee (verifică în manualul UMG 604-PRO)
RELAY_1_COIL_ADDR = 1000        # Adresă placeholder pentru Releul 1 (Digital Output 1)
RELAY_2_COIL_ADDR = 1001        # Adresă placeholder pentru Releul 2 (Digital Output 2)

# ================= PRAGURI DE ALARMĂ & HISTEREZIS =======
# Releu 1: Declanșat de supratensiune pe oricare fază (L1, L2 sau L3)
U_MAX_ON = 250.0        # V — activează Releul 1 dacă max(U_L1, U_L2, U_L3) >= 250 V
U_MAX_OFF = 245.0       # V — dezactivează Releul 1 când toate fazele scad <= 245 V

# Releu 2: Declanșat de THD ridicat (ex: EN 50160 limită tensiune = 8%)
THD_U_MAX_ON = 8.0      # % — activează Releul 2 dacă max(THD_U) >= 8.0%
THD_U_MAX_OFF = 6.5     # % — dezactivează Releul 2 când toate THD-urile scad <= 6.5%

# Memorie locală a stării releelor (sincronizată la pornire cu analizorul)
relay_states = {
    "relay_1": False,
    "relay_2": False,
}

# ================= CONFIGURARE INFLUXDB v2 ============
INFLUX_URL = "http://localhost:8086"
INFLUX_TOKEN = "TOKEN_UL_TAU_INFLUXDB"   # Generat din UI -> Load Data -> API Tokens
INFLUX_ORG = "organizatia_ta"
INFLUX_BUCKET = "energie"

# ================= CONFIGURARE MQTT =====================
MQTT_BROKER = "localhost"       # IP-ul broker-ului Mosquitto
MQTT_PORT = 1883                # Portul standard (8883 pentru TLS)
MQTT_USER = "admin"             # Utilizatorul configurat în Mosquitto
MQTT_PASSWORD = "parola_ta"     # Parola configurată în Mosquitto
MQTT_TOPIC_ALERTS = f"janitza/{DEVICE_TAG}/alerts"
# ========================================================

# Harta registrelor Modbus scalare (IEEE 754 Float, 32-bit / 2 registre, Big Endian)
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

# Blocuri de armonici: eticheta din tag-ul `phase` -> adresa de start
HARMONIC_BLOCKS = {
    "U_L1": 19200,  # Tensiune L1, ordin 1..40 [V]
    "U_L2": 19280,  # Tensiune L2, ordin 1..40 [V]
    "U_L3": 19360,  # Tensiune L3, ordin 1..40 [V]
    "I_L1": 19440,  # Curent L1, ordin 1..40 [A]
    "I_L2": 19520,  # Curent L2, ordin 1..40 [A]
    "I_L3": 19600,  # Curent L3, ordin 1..40 [A]
}


# ================= FUNCȚIE CUSTOM (OPȚIONALĂ) =========
def read_custom_sensor():
    """
    Citește o valoare externă opțională (ex: sondă temperatură, contor extern).
    Implicit returnează 0.0 (float).
    """
    return 0.0


# ================= NOTIFICĂRI MQTT ======================
def publish_mqtt_alert(relay_name, state, reason, value, unit):
    """Trimite o notificare JSON către broker-ul Mosquitto MQTT la schimbarea stării."""
    payload = {
        "device": DEVICE_TAG,
        "relay": relay_name,
        "state": "ON" if state else "OFF",
        "reason": reason,
        "value": round(value, 2),
        "unit": unit,
        "timestamp": datetime.now(timezone.utc).isoformat(),
    }

    try:
        publish.single(
            topic=MQTT_TOPIC_ALERTS,
            payload=json.dumps(payload),
            hostname=MQTT_BROKER,
            port=MQTT_PORT,
            auth={"username": MQTT_USER, "password": MQTT_PASSWORD},
            qos=1,         # Garantează livrarea mesajului cel puțin o dată
            retain=False,  # Nu păstrăm alarmele vechi ca mesaj retained
        )
        print(f"[MQTT] Alertă trimisă pe '{MQTT_TOPIC_ALERTS}': {relay_name} -> {payload['state']}")
    except Exception as e:
        print(f"[EROARE MQTT] Nu s-a putut trimite alerta: {e}")


# ================= FUNCȚII CONTROL & SINCRONIZARE RELEE ==
def sync_relay_states_from_device(client, unit_id=UNIT_ID):
    """Citește starea actuală a releelor direct din analizor la pornirea scriptului."""
    if not client.connect():
        print("[SINCRONIZARE] Nu s-a putut conecta la Janitza pentru citirea stării inițiale a releelor.")
        return

    try:
        r1 = client.read_coils(address=RELAY_1_COIL_ADDR, count=1, slave=unit_id)
        if not r1.isError() and r1.bits:
            relay_states["relay_1"] = bool(r1.bits[0])

        r2 = client.read_coils(address=RELAY_2_COIL_ADDR, count=1, slave=unit_id)
        if not r2.isError() and r2.bits:
            relay_states["relay_2"] = bool(r2.bits[0])

        print(
            f"[SINCRONIZARE] Stare inițială relee citită: "
            f"Releu 1={'ON' if relay_states['relay_1'] else 'OFF'}, "
            f"Releu 2={'ON' if relay_states['relay_2'] else 'OFF'}"
        )
    except Exception as e:
        print(f"[EXCEPȚIE SINCRONIZARE] Eroare la citirea releelor: {e}")
    finally:
        client.close()


def set_relay_1(client, state: bool, unit_id=UNIT_ID):
    """Activează (True) sau dezactivează (False) Releul 1 de pe Janitza."""
    try:
        result = client.write_coil(address=RELAY_1_COIL_ADDR, value=bool(state), slave=unit_id)
        if result.isError():
            print(f"[EROARE RELEU 1] Nu s-a putut seta starea {state} la adresa {RELAY_1_COIL_ADDR}")
            return False
        print(f"[RELEU 1] Setat la {'ON' if state else 'OFF'}")
        return True
    except Exception as e:
        print(f"[EXCEPȚIE RELEU 1] {e}")
        return False


def set_relay_2(client, state: bool, unit_id=UNIT_ID):
    """Activează (True) sau dezactivează (False) Releul 2 de pe Janitza."""
    try:
        result = client.write_coil(address=RELAY_2_COIL_ADDR, value=bool(state), slave=unit_id)
        if result.isError():
            print(f"[EROARE RELEU 2] Nu s-a putut seta starea {state} la adresa {RELAY_2_COIL_ADDR}")
            return False
        print(f"[RELEU 2] Setat la {'ON' if state else 'OFF'}")
        return True
    except Exception as e:
        print(f"[EXCEPȚIE RELEU 2] {e}")
        return False


def evaluate_alarm_relays(client, scalars):
    """Evaluează tensiunile și THD-ul, comandă releele cu histerezis și trimite alerte MQTT."""
    voltages = [
        scalars[k] for k in ("u_l1_n", "u_l2_n", "u_l3_n") if scalars.get(k) is not None
    ]
    thd_u_values = [
        scalars[k] for k in ("thd_u_l1", "thd_u_l2", "thd_u_l3") if scalars.get(k) is not None
    ]

    # --- Logică Releu 1 (Supratensiune) ---
    if voltages:
        max_u = max(voltages)
        if not relay_states["relay_1"] and max_u >= U_MAX_ON:
            print(f"[ALARMĂ] Supratensiune detectată ({max_u} V >= {U_MAX_ON} V)")
            if set_relay_1(client, True):
                relay_states["relay_1"] = True
                publish_mqtt_alert("relay_1", True, "supratensiune", max_u, "V")
        elif relay_states["relay_1"] and max_u <= U_MAX_OFF:
            print(f"[REVENIRE] Tensiune normalizată ({max_u} V <= {U_MAX_OFF} V)")
            if set_relay_1(client, False):
                relay_states["relay_1"] = False
                publish_mqtt_alert("relay_1", False, "tensiune_normalizata", max_u, "V")

    # --- Logică Releu 2 (THD-U) ---
    if thd_u_values:
        max_thd = max(thd_u_values)
        if not relay_states["relay_2"] and max_thd >= THD_U_MAX_ON:
            print(f"[ALARMĂ] THD-U ridicat ({max_thd}% >= {THD_U_MAX_ON}%)")
            if set_relay_2(client, True):
                relay_states["relay_2"] = True
                publish_mqtt_alert("relay_2", True, "thd_u_ridicat", max_thd, "%")
        elif relay_states["relay_2"] and max_thd <= THD_U_MAX_OFF:
            print(f"[REVENIRE] THD-U normalizat ({max_thd}% <= {THD_U_MAX_OFF}%)")
            if set_relay_2(client, False):
                relay_states["relay_2"] = False
                publish_mqtt_alert("relay_2", False, "thd_u_normalizat", max_thd, "%")


# ================= FUNCȚII MODBUS & INFLUXDB ==========
def registers_to_float(regs):
    """Convertește 2 registre 16-bit (Big Endian) în număr real (Float32)."""
    raw_bytes = struct.pack(">HH", regs[0], regs[1])
    return float(round(struct.unpack(">f", raw_bytes)[0], 4))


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
        values.append(float(round(struct.unpack(">f", raw_bytes)[0], 4)))
    return values


def read_janitza_data(client):
    """Citește valorile scalare, valoarea custom și blocurile de armonici."""
    scalars = {}
    harmonics = {}

    for name, address in REGISTERS.items():
        try:
            result = client.read_holding_registers(
                address=address, count=2, slave=UNIT_ID
            )
            if not result.isError():
                scalars[name] = registers_to_float(result.registers)
            else:
                print(f"[EROARE] Nu s-a putut citi {name} (adresa {address})")
        except Exception as e:
            print(f"[EXCEPȚIE] {name} ({address}): {e}")

    # Adăugăm valoarea custom ca ultim câmp (înainte de stările releelor)
    scalars["custom"] = float(read_custom_sensor())

    for phase, start_addr in HARMONIC_BLOCKS.items():
        try:
            block = read_harmonic_block(client, start_addr)
            if block is not None:
                harmonics[phase] = block
            else:
                print(f"[EROARE] Nu s-a putut citi blocul de armonici {phase} (start {start_addr})")
        except Exception as e:
            print(f"[EXCEPȚIE] Armonici {phase} ({start_addr}): {e}")

    return scalars, harmonics


def build_influx_points(ts_utc, scalars, harmonics):
    """Construiește lista de puncte InfluxDB (Line Protocol) pentru batch write."""
    points = []

    # 1. Punctul pentru măsurătorile scalare (include `custom` și stările releelor)
    if scalars:
        p_scalar = (
            Point("janitza_measurements")
            .tag("device", DEVICE_TAG)
            .time(ts_utc, WritePrecision.MS)
        )
        for field_name, val in scalars.items():
            p_scalar.field(field_name, val)
        points.append(p_scalar)

    # 2. Câte un punct per fază pentru armonici, cu tag `phase`
    for phase, values_list in harmonics.items():
        p_harm = (
            Point("janitza_harmonics")
            .tag("device", DEVICE_TAG)
            .tag("phase", phase)
            .time(ts_utc, WritePrecision.MS)
        )
        for order, val in enumerate(values_list, start=1):
            p_harm.field(f"H{order}", val)
        points.append(p_harm)

    return points


def main():
    print(f"Logger InfluxDB v2 + Alerte MQTT pornit. Interval: {INTERVAL_SECONDS}s.")
    print(f"Modbus: {MODBUS_HOST}:{MODBUS_PORT} -> InfluxDB: {INFLUX_URL} (bucket: {INFLUX_BUCKET})")
    print(f"MQTT Alerte: {MQTT_BROKER}:{MQTT_PORT} -> topic: {MQTT_TOPIC_ALERTS}\n")

    modbus_client = ModbusTcpClient(host=MODBUS_HOST, port=MODBUS_PORT, timeout=5)
    influx_client = InfluxDBClient(url=INFLUX_URL, token=INFLUX_TOKEN, org=INFLUX_ORG)
    write_api = influx_client.write_api(write_options=SYNCHRONOUS)

    # Sincronizăm starea reală a releelor înainte de a intra în bucla de monitorizare
    sync_relay_states_from_device(modbus_client)

    try:
        while True:
            start_time = time.time()
            ts_utc = datetime.now(timezone.utc)

            if modbus_client.connect():
                scalars, harmonics = read_janitza_data(modbus_client)

                # Evaluăm alarmele, comandăm releele și trimitem alerte MQTT la schimbare
                evaluate_alarm_relays(modbus_client, scalars)
                modbus_client.close()

                # Adăugăm starea actualizată a releelor în datele salvate în InfluxDB
                scalars["relay_1_state"] = 1.0 if relay_states["relay_1"] else 0.0
                scalars["relay_2_state"] = 1.0 if relay_states["relay_2"] else 0.0

                points = build_influx_points(ts_utc, scalars, harmonics)
                if points:
                    try:
                        write_api.write(bucket=INFLUX_BUCKET, org=INFLUX_ORG, record=points)
                        print(
                            f"[{ts_utc.isoformat()}] Salvat în InfluxDB "
                            f"({len(points)} puncte | U1={scalars.get('u_l1_n')} V | "
                            f"P_tot={scalars.get('p_total')} W | "
                            f"R1={int(scalars['relay_1_state'])} R2={int(scalars['relay_2_state'])} | "
                            f"custom={scalars.get('custom')})."
                        )
                    except Exception as e:
                        print(f"[{ts_utc.isoformat()}] [EROARE INFLUXDB] {e}")
            else:
                print(
                    f"[{ts_utc.isoformat()}] [EROARE] Nu s-a putut conecta la "
                    f"Modbus {MODBUS_HOST}:{MODBUS_PORT}"
                )

            elapsed = time.time() - start_time
            sleep_time = max(0, INTERVAL_SECONDS - elapsed)
            time.sleep(sleep_time)

    except KeyboardInterrupt:
        print("\nOprire manuală de la tastatură.")
    finally:
        modbus_client.close()
        influx_client.close()


if __name__ == "__main__":
    main()
