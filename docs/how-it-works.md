# How it works

## 1. Diagnosis

A scrambled file starts like this:

```
25 25 25 05 43 51 5c 55 4c 56 4a 48 ...      %%%.CQ\ULVJH
```

XOR it with `0x25` and you get `00 00 00 20 66 74 79 70` = a 32-byte `ftyp` box, the standard
start of an MP4. The key is therefore `data[4] ^ ord('f')`.

The end of the file carries a trailer the app appends:

```
00000044 'bdve'
  00000030 'crpt' 00000001 00000003 <32-byte blob>
  0000000c 'size' 00000044          <- total trailer length (68)
```

## 2. Why "XOR everything" isn't enough

XORing the whole file gives a valid box tree (`ftyp`, `free`, `mdat`, `moov`), so the container
opens, but the frames don't decode:

```
Invalid NAL unit size (623191341 > 46897)
```

`623191341 = 0x2525252D`, which is a plain `00 00 00 08` length field that got XORed by mistake.
So only **some** of the bytes were scrambled.

## 3. Mapping scrambled vs plain regions

Every H.264 sample in `mdat` is a chain of `[4-byte length][NAL unit]` records that must tile
the sample exactly. For each sample we test the chain on the raw bytes and on the XORed bytes:
whichever parses cleanly tells us the state of those length-field bytes. (Audio frames can be
classified the same way by test-decoding them.)

The switch points turned out to be perfectly periodic:

- scrambled blocks start at `j × 441333`
- each is `204514` bytes long

The period is pinned down by finding every integer `T` that puts every known scrambled point
inside a block and every known plain point outside one. Each surviving `T` leaves a narrow
range of valid block lengths.

## 4. Exact fine-tuning

A block edge usually falls inside a large compressed frame, where the NAL structure can't show
the exact byte. For those edges the tool test-decodes the straddling frames (with PyAV) for
each candidate value and keeps the one that decodes with zero errors. A quick pass over a few
frames comes first, then a full check of the survivors.

## 5. Result

`apply_pattern()` takes the XORed bytes inside each block and the raw bytes elsewhere, and the
trailer is dropped. The output is bit-for-bit the original MP4. Nothing is re-encoded.

## 6. Version 2: no assumptions

Your second file (from CapCut) used a different key and a different pattern, so v2 measures
everything, including the offset of the first block:

- **Mixed frames:** a frame that switches state part-way through is parsed by allowing the
  NAL-length chain to switch between plain and scrambled reading. This pins edges inside big frames.
- **Circle test:** for a candidate period `T`, every known point is placed at `offset mod T`.
  Scrambled points must occupy one contiguous arc and plain points the rest. Anything else
  rules `T` out. The arc boundaries give the start and end ranges directly.
- **Audio edges:** an AAC frame that decodes neither fully plain nor fully scrambled contains an
  edge. Trying every split and keeping the ones whose decoded audio is smooth gives the edge to
  within a few bytes.
- **Separate start/end search:** block starts only depend on `(T, start)` and ends only on
  `(T, end)`, so they are scored separately (additive, not multiplicative), on all cores.
- **Verification and fallback:** the top combinations are fully decoded. If none is perfect, a
  broader search runs without the audio hints. Only a zero-error result is saved as `_fixed`.
