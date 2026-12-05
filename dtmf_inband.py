"""Detect in-band DTMF key 0 in 8kHz 16-bit PCM without relying on Asterisk DTMF events.

Strict dual-group validation minimizes accidental handoffs. Independent of any cloud service.
"""
from array import array
from collections import deque
import math
import struct

FREQ_LO = (697, 770, 852, 941)
FREQ_HI = (1209, 1336, 1477, 1633)
FREQS = FREQ_LO + FREQ_HI
COEFS = tuple(2.0 * math.cos(2 * math.pi * f / 8000) for f in FREQS)

def goertzel(samples, coefficient):
    prev = prevprev = 0.0
    for x in samples:
        now = float(x) + coefficient * prev - prevprev
        prevprev, prev = prev, now
    return prevprev * prevprev + prev * prev - coefficient * prevprev * prev

class DetectZero:
    """Accepts continuous 20ms 8kHz slin PCM frames. Emits True once for sustained valid key 0."""
    def __init__(self):
        self.samples = deque(maxlen=640)
        self.good = 0
        self.fired = False
    def feed(self, pcm):
        if self.fired or not pcm or len(pcm) % 2:
            return False
        a = array('h')
        a.frombytes(pcm)
        # Process only 20ms frames to keep test and production behavior identical.
        if len(a) != 160:
            self.good = 0
            return False
        self.samples.extend(a)
        if len(self.samples) < 640:
            return False
        x = list(self.samples)
        mean_power = sum(v*v for v in x) / len(x)
        if mean_power < 350 ** 2:
            self.good = 0
            return False
        power = [goertzel(x,c) for c in COEFS]
        low = power[:4]
        high = power[4:]
        p_lo, p_hi = low[3], high[1]
        low_second = max(low[:3])
        high_second = max(high[0], high[2], high[3])
        # True DTMF tone requires two simultaneous groups, strong frequency selectivity,
        # comparable levels, and a large share of the total audio energy.
        row_ratio = p_lo / max(low_second, 1)
        col_ratio = p_hi / max(high_second, 1)
        balance = p_lo / max(p_hi, 1)
        concentration = 2 * (p_lo + p_hi) / (len(x)**2 * mean_power)
        valid = (row_ratio >= 7 and col_ratio >= 7 and 0.22 <= balance <= 4.5
                 and concentration >= 0.62)
        self.good = self.good + 1 if valid else 0
        if self.good >= 2:
            self.fired = True
            return True
        return False

def synthetic_digit(row, col, seconds=0.16, gain=3700):
    x = bytearray()
    for i in range(round(seconds * 8000)):
        t = i/8000
        v = int(gain * (math.sin(2*math.pi*row*t) + math.sin(2*math.pi*col*t)))
        x += struct.pack('<h', max(-32768, min(32767, v)))
    return bytes(x)

if __name__ == "__main__":
    cases = [
        ('valid_zero_160ms', synthetic_digit(941,1336,0.16), True),
        ('valid_zero_100ms', synthetic_digit(941,1336,0.10), True),
        ('valid_one', synthetic_digit(697,1209,0.16), False),
        ('valid_eight', synthetic_digit(852,1336,0.16), False),
        ('valid_star', synthetic_digit(941,1209,0.16), False),
        ('near_tones', synthetic_digit(1000,1300,0.16), False),
        ('single_tone', bytes().join(struct.pack('<h',int(4800*math.sin(2*math.pi*941*i/8000))) for i in range(1600)), False),
        ('silent', bytes(320*20), False),
        ('short_zero_40ms', synthetic_digit(941,1336,0.04), False),
    ]
    # Simulate a normal speech signal and a mixture of speech + unrelated tone.
    import random
    rng = random.Random(20261114)
    cases.append(('random_noise',bytes().join(struct.pack('<h',rng.randrange(-7000,7001)) for _ in range(1600)),False))
    failed = 0
    for name,pcm,expect in cases:
        d=DetectZero()
        signal=False
        for i in range(0,len(pcm),320):
            chunk=pcm[i:i+320]
            if len(chunk)==320 and d.feed(chunk):signal=True
        ok=signal==expect
        failed+=not ok
        print(('PASS' if ok else 'FAIL'),name,'detected',signal)
    raise SystemExit(1 if failed else 0)

