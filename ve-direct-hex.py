import serial

PORT = "COM4"  # sau "/dev/ttyUSB0" pe Linux
BAUD = 19200

COMMANDS = {
    "H1 (Deepest discharge, x0.1 Ah)": b":70003004B\n",
    "H4 (Charge cycles)": b":703030048\n",
    "H17 (Total discharged, x0.01 kWh)": b":71003003B\n",
}

def parse_hex_response(line: str):
    # Exemplu răspuns: :700030052030000... (ultimii 2 chars = checksum)
    data_hex = line[9:-2]  # elimină ':7' + ID(4) + flags(2) și checksum(2)
    raw_bytes = bytes.fromhex(data_hex)
    # Convertire din little-endian în număr întreg (cu semn pentru H1 dacă e cazul)
    return int.from_bytes(raw_bytes, byteorder="little", signed=False)

with serial.Serial(PORT, BAUD, timeout=2) as ser:
    for name, cmd in COMMANDS.items():
        ser.reset_input_buffer()
        ser.write(cmd)
        while True:
            line = ser.readline().decode("ascii", errors="ignore").strip()
            if line.startswith(":7"):
                val = parse_hex_response(line)
                print(f"{name}: raw={val} | frame={line}")
                break
