# E.W.A. 2.0

E.W.A. is my voice assistant project built with Raspberry Pi. I use it to control lights, check my calendar and talk to a local AI model.

**For now, E.W.A. only understands and speaks Polish.** The project is still in development.

## Hardware

- Raspberry Pi 3 A+ with a ReSpeaker 2-Mics v2.0 and a speaker.
- Raspberry Pi 5 with 4 GB RAM.
- USB connection between the two boards, with separate power supplies.
- ESP32 controller from my [SmartRoom](https://github.com/Wudker/SmartRoom) project for the lights.

## How it works

The Pi 3 handles the microphone, speech recognition and speaker. The Pi 5 runs the AI model, handles commands and generates spoken replies.

I use Vosk for speech recognition, Ollama for the AI model and Piper for speech output. These run locally. Google Calendar needs an internet connection.

## Features

- Voice commands in Polish, activated by saying “Ewa” or pressing Enter.
- SmartRoom light control through MQTT: on/off, brightness, supported colors and effects.
- Reading Google Calendar events and adding new ones after confirmation.
- A browser panel for SmartRoom, built with Node-RED.


Setup instructions are currently in Polish:

- [Installation](Software/instalation/README.md)
- [Version 2.1 update](Software/instalation/EWA_2_1.md)
- [Backup and recovery](Software/instalation/RECOVERY.md)

## Next steps

I want to improve command recognition, reduce response time and connect more devices.


