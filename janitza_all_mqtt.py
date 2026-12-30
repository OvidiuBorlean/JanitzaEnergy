def evaluate_alarm_relays(client, scalars):
    """Evaluează tensiunile și THD-ul, comandă releele cu histerezis și notifică prin MQTT."""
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
