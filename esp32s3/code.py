import time
import board
import busio
import supervisor
import adafruit_amg88xx
from adafruit_ble import BLERadio
from adafruit_ble.advertising.standard import ProvideServicesAdvertisement
from adafruit_ble.services.nordic import UARTService

i2c = busio.I2C(board.SCL, board.SDA)
amg = None
probe_errors = []
for address in [0x69, 0x68]:
    try:
        amg = adafruit_amg88xx.AMG88XX(i2c, addr=address)
        break
    except ValueError as e:
        probe_errors.append("0x{:02X}: {}".format(address, e))
        continue

if not amg:
    print("HARDWARE FAULT: Sensor not detected. Tried " + "; ".join(probe_errors))
    print("Fix: check the AMG88xx wiring (SDA/SCL, 3V3, GND) and that it answers at I2C address 0x69 or 0x68.")
    while True:
        time.sleep(1)

ble = BLERadio()
ble.name = "OSINT_THERMAL"
uart = UARTService()
advertisement = ProvideServicesAdvertisement(uart)

ble.start_advertising(advertisement)
stream_enabled = False

# Errors are printed to USB serial (the page ignores lines that are not 64 values).
# Each distinct error is printed when it first appears and then at most every 5 s.
last_error = None
last_error_time = 0.0

def report_error(msg):
    global last_error, last_error_time
    now = time.monotonic()
    if msg != last_error or now - last_error_time >= 5:
        print("ERROR: " + msg)
        last_error = msg
        last_error_time = now

while True:
    try:
        # 1. Capture Frame Data
        flat_pixels = []
        for row in amg.pixels:
            flat_pixels.extend(row)
        
        # Format string to 1 decimal place to prevent BLE MTU fragmentation
        pixel_strs = ["{:.1f}".format(temp) for temp in flat_pixels]
        out_str = ",".join(pixel_strs)
        
        # 2. Hardware USB Serial Uplink (Always active if USB is connected)
        if supervisor.runtime.serial_connected:
            print(out_str)
            
        # 3. Wireless BLE Uplink (Requires Command-Response Handshake)
        if ble.connected:
            if uart.in_waiting:
                raw_bytes = uart.read(uart.in_waiting)
                if b"START" in raw_bytes:
                    stream_enabled = True
                elif b"STOP" in raw_bytes:
                    stream_enabled = False
                    
            if stream_enabled:
                uart.write((out_str + "\n").encode("utf-8"))
        else:
            stream_enabled = False
            if not ble.advertising:
                try:
                    ble.start_advertising(advertisement)
                except Exception as e:
                    report_error("BLE advertising restart failed, device not discoverable over Bluetooth: {!r}".format(e))

    except Exception as e:
        # Keep running so the loop can recover, but never hide the failure.
        report_error("Frame capture/uplink failed, frame dropped: {!r}".format(e))
        
    time.sleep(0.1) # Maintain 10Hz hardware refresh rate