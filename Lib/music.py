import asyncio
import math
import numpy as np
import sounddevice as sd


class Scratch3MusicBlocks:
    def __init__(self, runtime=None, sample_rate=44100):
        self.runtime = runtime
        self._tempo = 60  # Default Scratch tempo (BPM)
        self._instrument = 1  # Default: 1 (Piano)
        self.sample_rate = sample_rate

    def get_info(self):
        return {
            'id': 'music',
            'name': 'Music',
            'blocks': [
                {
                    'opcode': 'playDrumForBeats',
                    'blockType': 'command',
                    'text': 'play drum [DRUM] for [BEATS] beats',
                    'arguments': {
                        'DRUM': {'type': 'number', 'defaultValue': 1},
                        'BEATS': {'type': 'number', 'defaultValue': 0.25}
                    }
                },
                {
                    'opcode': 'restForBeats',
                    'blockType': 'command',
                    'text': 'rest for [BEATS] beats',
                    'arguments': {
                        'BEATS': {'type': 'number', 'defaultValue': 0.25}
                    }
                },
                {
                    'opcode': 'playNoteForBeats',
                    'blockType': 'command',
                    'text': 'play note [NOTE] for [BEATS] beats',
                    'arguments': {
                        'NOTE': {'type': 'number', 'defaultValue': 60},
                        'BEATS': {'type': 'number', 'defaultValue': 0.25}
                    }
                },
                {
                    'opcode': 'setInstrument',
                    'blockType': 'command',
                    'text': 'set instrument to [INSTRUMENT]',
                    'arguments': {
                        'INSTRUMENT': {'type': 'number', 'defaultValue': 1}
                    }
                },
                {
                    'opcode': 'setTempo',
                    'blockType': 'command',
                    'text': 'set tempo to [TEMPO]',
                    'arguments': {
                        'TEMPO': {'type': 'number', 'defaultValue': 60}
                    }
                },
                {
                    'opcode': 'changeTempo',
                    'blockType': 'command',
                    'text': 'change tempo by [TEMPO]',
                    'arguments': {
                        'TEMPO': {'type': 'number', 'defaultValue': 20}
                    }
                },
                {
                    'opcode': 'getTempo',
                    'blockType': 'reporter',
                    'text': 'tempo'
                }
            ]
        }

    # --- Helper: Convert beats to seconds based on current tempo ---
    def _beats_to_sec(self, beats):
        try:
            val = float(beats)
            if math.isnan(val):
                val = 0.0
        except (ValueError, TypeError):
            val = 0.0
        clamped_beats = max(0.0, val)
        return (60.0 / self._tempo) * clamped_beats

    # --- Helper: Async sleep to yield execution like Scratch threads ---
    async def _wait(self, seconds):
        await asyncio.sleep(seconds)

    # 1. play drum (DRUM) for (BEATS) beats
    async def play_drum_for_beats(self, args, util=None):
        try:
            drum = round(float(args.get('DRUM', 1))) or 1
        except (ValueError, TypeError):
            drum = 1

        duration_sec = self._beats_to_sec(args.get('BEATS', 0.25))
        if duration_sec <= 0:
            return

        self._trigger_drum_synth(drum)
        await self._wait(duration_sec)

    # 2. rest for (BEATS) beats
    async def rest_for_beats(self, args, util=None):
        duration_sec = self._beats_to_sec(args.get('BEATS', 0.25))
        if duration_sec <= 0:
            return
        await self._wait(duration_sec)

    # 3. play note (NOTE) for (BEATS) beats
    async def play_note_for_beats(self, args, util=None):
        try:
            note = float(args.get('NOTE', 60)) or 60.0
        except (ValueError, TypeError):
            note = 60.0

        duration_sec = self._beats_to_sec(args.get('BEATS', 0.25))
        if duration_sec <= 0:
            return

        self._trigger_note_synth(note, duration_sec)
        await self._wait(duration_sec)

    # 4. set instrument to (INSTRUMENT)
    def set_instrument(self, args, util=None):
        try:
            inst = round(float(args.get('INSTRUMENT', 1))) or 1
        except (ValueError, TypeError):
            inst = 1

        # Scratch supports instruments 1 through 21
        self._instrument = max(1, min(21, inst))
        if util and 'target' in util and util['target'] is not None:
            util['target'].current_instrument = self._instrument

    # 5. set tempo to (TEMPO)
    def set_tempo(self, args):
        try:
            tempo = float(args.get('TEMPO', 60))
            if not math.isnan(tempo):
                # Scratch clamps tempo between 20 and 500 BPM
                self._tempo = max(20.0, min(500.0, tempo))
        except (ValueError, TypeError):
            pass

    # 6. change tempo by (TEMPO)
    def change_tempo(self, args):
        try:
            delta = float(args.get('TEMPO', 0))
            if not math.isnan(delta):
                self.set_tempo({'TEMPO': self._tempo + delta})
        except (ValueError, TypeError):
            pass

    # 7. tempo (Reporter)
    def get_tempo(self):
        return self._tempo

    # --- Basic Audio Synthesis (mirrors Web Audio API behavior) ---
    def _trigger_note_synth(self, midi_note, duration_sec):
        num_samples = int(self.sample_rate * duration_sec)
        if num_samples <= 0:
            return

        t = np.linspace(0, duration_sec, num_samples, endpoint=False)
        freq = 440.0 * (2.0 ** ((midi_note - 69.0) / 12.0))

        # Map Scratch instrument IDs roughly to waveforms
        waveforms = ['triangle', 'sine', 'square', 'sawtooth']
        wave_type = waveforms[(self._instrument - 1) % len(waveforms)]

        phase = (freq * t) % 1.0
        if wave_type == 'sine':
            wave = np.sin(2.0 * np.pi * freq * t)
        elif wave_type == 'triangle':
            wave = 2.0 * np.abs(2.0 * phase - 1.0) - 1.0
        elif wave_type == 'square':
            wave = np.where(phase < 0.5, 1.0, -1.0)
        elif wave_type == 'sawtooth':
            wave = 2.0 * phase - 1.0

        # Exponential decay envelope: gain 0.25 -> 0.001
        envelope = 0.25 * ((0.001 / 0.25) ** (t / duration_sec))
        audio = (wave * envelope).astype(np.float32)

        # Non-blocking playback so _wait() controls exact timing
        sd.play(audio, self.sample_rate)

    def _trigger_drum_synth(self, drum_id):
        duration_sec = 0.15
        num_samples = int(self.sample_rate * duration_sec)
        t = np.linspace(0, duration_sec, num_samples, endpoint=False)

        # Simple pitch drop for kick/tom vs higher snap for snare/hat
        base_freq = 100.0 if drum_id == 2 else 220.0
        end_freq = 30.0

        # Instantaneous frequency exponential ramp: f(t) = f0 * (f1/f0)^(t/T)
        # Integrated phase for smooth continuous sine sweep
        k = end_freq / base_freq
        phase = (base_freq * duration_sec / np.log(k)) * ((k ** (t / duration_sec)) - 1.0)
        wave = np.sin(2.0 * np.pi * phase)

        # Exponential decay envelope: gain 0.4 -> 0.01
        envelope = 0.4 * ((0.01 / 0.4) ** (t / duration_sec))
        audio = (wave * envelope).astype(np.float32)

        sd.play(audio, self.sample_rate)


# --- Example Usage ---
async def main():
    music = Scratch3MusicBlocks()
    music.set_tempo({'TEMPO': 120})
    
    # Play a quick melody + drum beat
    await music.play_drum_for_beats({'DRUM': 2, 'BEATS': 0.5})
    await music.play_note_for_beats({'NOTE': 60, 'BEATS': 0.5})  # C4
    await music.play_note_for_beats({'NOTE': 64, 'BEATS': 0.5})  # E4
    await music.play_note_for_beats({'NOTE': 67, 'BEATS': 0.5})  # G4
    await music.play_drum_for_beats({'DRUM': 1, 'BEATS': 0.5})
    await music.play_note_for_beats({'NOTE': 72, 'BEATS': 1.0})  # C5

if __name__ == '__main__':
    asyncio.run(main())
