import sqlite3
import pandas as pd
from datetime import datetime

# ================= CONFIGURARE =================
DB_FILE = "janitza_umg604.db"
# Numele fișierului Excel va include data și ora exportului
OUTPUT_EXCEL = f"janitza_export_{datetime.now().strftime('%Y%m%d_%H%M')}.xlsx"
# ===============================================


def export_sqlite_to_excel(db_path, excel_path):
    """Exportă tabelele `measurements` și `harmonics` într-un fișier Excel cu 2 sheet-uri."""
    try:
        conn = sqlite3.connect(db_path)

        # Citim ambele tabele în DataFrame-uri pandas
        print(f"Citire date din {db_path}...")
        df_measurements = pd.read_sql_query(
            "SELECT * FROM measurements ORDER BY timestamp ASC", conn
        )
        df_harmonics = pd.read_sql_query(
            "SELECT * FROM harmonics ORDER BY timestamp ASC, phase ASC", conn
        )
        conn.close()

        # Scriem ambele DataFrame-uri în același fișier Excel
        print(f"Generare fișier Excel: {excel_path}...")
        with pd.ExcelWriter(excel_path, engine="openpyxl") as writer:
            df_measurements.to_excel(writer, sheet_name="Measurements", index=False)
            df_harmonics.to_excel(writer, sheet_name="Harmonics", index=False)

        print(
            f"Export finalizat cu succes!\n"
            f"  - Measurements: {len(df_measurements)} rânduri\n"
            f"  - Harmonics: {len(df_harmonics)} rânduri\n"
            f"  - Fișier: {excel_path}"
        )

    except sqlite3.Error as e:
        print(f"[EROARE SQLITE] Nu s-a putut citi baza de date: {e}")
    except Exception as e:
        print(f"[EROARE] Export eșuat: {e}")


if __name__ == "__main__":
    export_sqlite_to_excel(DB_FILE, OUTPUT_EXCEL)
