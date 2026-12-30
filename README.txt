ECODAN MONITOR    /    Windows 10 and 11    /    Read only

1. Install 64-bit Python 3.12 or newer from https://www.python.org/downloads/windows/
   Include the Python launcher. Extract the entire ZIP into a writable folder.
2. Double-click Start.cmd. The first run downloads the Python dependencies.
   Choose 1 for demo, 2 for classic MELCloud, 3 for MELCloud Home, 4 for both.
   Use only services where your air-to-water unit is already registered.
   Each service must have one air-to-water unit. No migration or pairing is done.
3. For PC only press Enter at the sharing prompt. For your phone, type y and
   select your PC's private Wi-Fi/Ethernet IPv4 address by typing it in full.
   Use only a trusted home network. Allow Python on Private networks only if
   Windows Firewall asks. No login or encryption protects dashboard readings
   or CSV on this LAN. Never forward port 8787 or expose it to the internet.
4. Type credentials only into the local Windows console. Passwords are hidden,
   used by the community clients to connect to Mitsubishi and not saved by
   this application. Keep the console running and the PC awake. After reboot
   or Ctrl+C run Start.cmd again and sign in. No Windows service is installed.
5. On the PC visit http://127.0.0.1:8787 and on your phone on the same Wi-Fi
   use the other URL printed in the console. Switch sources in the dropdown.
   Choose 1h, 6h or 24h. History lives in %LOCALAPPDATA%\EcodanMonitor.
   Data is kept separately for each source and unit, demo uses a separate DB.
   Records older than 30 days are pruned on the next sample. CSV uses PC time
   with UTC offset. Set Windows time zone to Madrid. Graph uses Madrid time.

FIRST CHECK
Compare the displayed tank reading and mode with the FTC. During a cold draught
note the time, take a photo of the FTC symbols, then export CSV after recovery.
A rising tank during Hot water suggests cylinder priority. Possible defrost
uses the classic library's defrost status or the owner-reported DefrostMode 2
during idle/heating. Verify with the FTC, especially if this coincides with
freeze protection. Check the flag column for overlapping events. Blank values
mean unavailable. Do not treat a missing flag as proof of no defrost.
When the service repeats a device timestamp, duplicate readings are skipped.
Cloud poll time is not the unit measurement time. Cached readings and outages
can skew counts and durations. Gaps over 105 seconds split episodes. System
flow is not necessarily water delivered to the fan coil. Assumes Celsius.

If sign-in fails, stop with Ctrl+C, confirm the service and login in the app.
Some accounts or login challenges may not work with these unofficial clients.
No commands to the heat pump or Beca are implemented. Keep the FTC schedule.
Offline checks after installation from this directory in Command Prompt:
.venv\Scripts\python.exe check.py

Clients
https://github.com/vilppuvuorinen/pymelcloud
https://github.com/erwindouna/aiomelcloudhome
