"""
ESP32 Serial Monitor
Reads and displays ESP32 serial output over USB.
Usage: python3 serial_monitor.py
"""

import serial
import sys

PORT = "/dev/ttyUSB0"
BAUD_RATE = 115200

def main():
    try:
        ser = serial.Serial(PORT, BAUD_RATE, timeout=1)
        print(f"Listening to ESP32 on {PORT} at {BAUD_RATE} baud...")
        print("Press Ctrl+C to stop\n")

        while True:
            line = ser.readline().decode("utf-8", errors="ignore").strip()
            if line:
                print(line)

    except serial.SerialException as e:
        print(f"Error: {e}")
        print("Make sure the ESP32 is connected and the port is correct.")
        sys.exit(1)
    except KeyboardInterrupt:
        print("\nStopped.")
        ser.close()

if __name__ == "__main__":
    main()
