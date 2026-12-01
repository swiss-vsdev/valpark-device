"""Configure l'APN et ouvre la session data du SIM7600 (mode RNDIS)."""
import os
import sys
import time

from valpark.sensors import find_at_port

apn = os.getenv("VALPARK_APN", "internet")
port = find_at_port(os.getenv("VALPARK_GNSS_PORT", "/dev/ttyUSB2"))
if port is None:
    sys.exit("aucun port AT trouvé")

import serial

with serial.Serial(port, 115200, timeout=2) as modem:
    for command in (f'AT+CGDCONT=1,"IP","{apn}"', "AT$QCRMCALL=1,1"):
        modem.write((command + "\r\n").encode())
        time.sleep(1)
        answer = modem.read(modem.in_waiting or 4096).decode(errors="replace")
        print(command, "->", answer.strip().replace("\r", "|"))
