# Video models

An agent with media tools makes video with `generate_video`. `list_capabilities` lists the video models it can name for
each capability (`text_to_video`, `image_to_video`), with each model's limits and an estimated price for the length it was
asked about. A request that names a model runs on that model or is refused; it never becomes another model.

`MiniMax-Hailuo-2.3` is no longer offered since 0.46.0. `minimax/minimax-h3-max` and `minimax/minimax-h3` take its place. A
request that still names it is refused, and nothing is charged.

## What each model can do, and what is offered here

What a model can do is its vendor's own documentation. What is offered is what this server asks of it and was checked.
Where they differ, the offer is narrower, and only what is offered is listed by `list_capabilities`.

| Model | Through | Model (vendor docs) | Offered here | Price (estimate) | Checked |
|---|---|---|---|---|---|
| `bytedance/seedance-2.5`, text to video | Vercel AI Gateway | 4-30 s; 480p, 720p, 1080p; 16:9, 4:3, 1:1, 3:4, 9:16, 21:9 | 4-15 s at 854x480 (16:9) | $0.102508 per second | live render |
| `bytedance/seedance-2.5`, image to video | Vercel AI Gateway | as above; starting picture as a link | 4-15 s at 480p; 16:9, 9:16, 1:1, or the picture's own shape | $0.102508 per second | live render, 2026-12-04 |
| `kling-v3`, text or image to video | TokenRouter | up to 15 s; 720p to 4K | up to 15 s (1 s refused); starting picture accepted | $0.112 per second | text: live render; image: request accepted, no live render |
| `kling-v2-6` | TokenRouter | not on Kling's current price list | up to 15 s (1 s refused) | none known | request accepted |
| `minimax/minimax-h3-max`, text or image to video | Vercel AI Gateway | 5-15 s; 480p, 768p; 16:9, 4:3, 1:1, 3:4, 9:16, 21:9; starting picture as a link | 5-15 s at 768p; 16:9, 9:16, 1:1, or the picture's own shape | $0.08 per second | live render, 2026-12-04 (about 27 s a clip) |
| `minimax/minimax-h3`, text or image to video | Vercel AI Gateway | 4-15 s; 768p, 2k; the same shapes; starting picture as a link | 4-15 s at 768p; 16:9, 9:16, 1:1, or the picture's own shape | $0.08 per second | live render, 2026-12-04 (about 2 min a clip) |
| `alibaba/wan-v3.0-video`, text or image to video | Vercel AI Gateway | 2-30 s; 480p, 720p, 1080p | 2-15 s at 720p; 16:9, 9:16, or the picture's own shape | $0.10 per second | live render, 2026-12-17 (about 80 s a clip) |
| `klingai/kling-v3.0-t2v`, `klingai/kling-v3.0-i2v` | Vercel AI Gateway | 3-15 s; 16:9, 9:16, 1:1 | 3-15 s at 720p; 16:9, 9:16, or the picture's own shape | $0.168 per second silent, $0.252 with sound | live render, 2026-12-17 (about 80 s a clip) |
| `google/veo-3.1-fast-generate-001`, text or image to video | Vercel AI Gateway | 4, 6 or 8 s; 720p, 1080p; 16:9, 9:16 | 4, 6 or 8 s at 720p; 16:9, 9:16 (a starting picture of another shape is cropped) | $0.15 per second with sound, $0.10 silent | live render, 2026-12-17 (about 1 min a clip) |
| `spacexai/grok-imagine-video-1.5`, text or image to video | Vercel AI Gateway | 1-15 s; 480p, 720p | 1-15 s at 480p; 16:9, 9:16, or the picture's own shape | $0.08 per second, and $0.01 for a starting picture | live render, 2026-12-17 (about 45 s a clip) |
| `happyhorse-1.0-t2v` | TokenRouter | 3-15 s; 720P, 1080P | 3-15 s at 1920x1080; watermarked, so only with `allow_watermark` | $0.2375 per second | live render |
| `dreamina-seedance-2-5-hc` | TokenRouter | the Seedance 2.5 family | text only; returns about 6 s at 1280x720 whatever length is asked | none known | live render |
| `kling-v3-omni`, `kling-3.0-turbo` | TokenRouter | Kling 3.0 Omni / Turbo | listed but failing at the relay | none known | failing |

## Making a clip from a picture, with or without a public address

Two kinds of model start a clip from a picture:

- **The picture is sent in the request:** Wan 3.0, Kling 3.0, Veo 3.1 Fast and Grok Imagine Video 1.5. Nothing needs to
  reach this server, so they work on a laptop. The picture is sent as a JPEG of at most 200 KB, since the vendor takes at
  most 300 KiB for a request. A phone photo is turned upright, and what its file says beside the picture, such as where it
  was taken, is not sent. A PNG or JPEG may have up to 40 megapixels and a WebP up to 12. The picture kept in the task is
  not changed.
- **The vendor fetches the picture from a link:** Seedance 2.5 and MiniMax H3. They need `HARNESS_PUBLIC_BASE_URL` set to an
  `https://` address ([below](#seedance-image-to-video)). Without one, `list_capabilities` shows them as not available and says why.

A clip made from a picture keeps the picture's shape, so its frame size is not always the one in the table: the same 16:9
picture came back 1270x724 from Wan, 1268x724 from Kling, 1280x720 from Veo and 720x416 from Grok. `export_timeline` and
ViMax bring every clip to one size when they join them.

## Joining clips on a small machine

`export_timeline` joins a film with one ffmpeg. The film's files are streamed between the store and the disk, so a long film
does not need to fit in the gateway's memory, and ffmpeg is held to a few threads, since every thread of every clip holds
frames of its own:

| Setting | Unset | Meaning |
|---|---|---|
| `HR_MEDIA_FFMPEG_THREADS` | the container's CPU limit; 2 when it has none | Threads for each clip, the filters and the encoder. A larger number is faster on a large machine and takes more memory. |
| `HR_MEDIA_FFMPEG_MAX_BYTES` | no limit on address space | The most address space one ffmpeg may take, in bytes. A film that needs more is refused with a sentence, and the gateway stays up. `2147483648` leaves room for six shots at 1080p. |

A film's memory grows with the number of its shots, and only this setting limits it. In the image, reading one frame is also
stopped at 2 GiB of memory; a larger `HR_MEDIA_FFMPEG_MAX_BYTES` raises that.

Every file ffmpeg opens is a local one: a file that names an address to fetch from (a playlist kept as a clip) is not
followed.

## Prices

Every video model is priced by the clip's length on its vendor's terms, per second. A model with no known price has no
estimate, and neither does a clip of unknown length. This server bills nothing itself: the vendor bills the owner of the key the deployment is
connected with. The estimates are what an agent plans with (`list_capabilities`) and what a job records.

## Sound

Asked the same way, the models differ: a Kling clip is silent, and a clip from any other model in the table below has a
sound track the model makes with the picture. `generate_video` takes `audio` to say which is wanted:

- **Left out:** each model does what it does by itself, as before. A film cut from clips of two models can have sound in
  some shots and none in others.
- **`audio: true` or `audio: false`:** the clip has sound, or has none, or the request is refused. Only a model measured
  for sound is used. Another is skipped, as a model that cannot hold an asked shape is.

`list_capabilities` takes `audio` too, and answers with the model and the estimate for that request. A measured model's
`limits.sound` says what its clip has by itself (`default`).

| Model | By itself | The other state | Price |
|---|---|---|---|
| `kling-v3`, image to video | silent | sound, with `audio: true` | $0.112 per second silent; $0.168 per second with sound |
| `bytedance/seedance-2.5`, text to video | sound | silent, with `audio: false` | $0.102508 per second, with sound or silent (the two were charged the same) |
| `bytedance/seedance-2.5`, image to video | sound | silent, with `audio: false` | $0.102508 per second, with sound or silent (measured 2026-12-11) |
| `alibaba/wan-v3.0-video` | sound | silent, with `audio: false` | $0.10 per second either way |
| `klingai/kling-v3.0-t2v`, `klingai/kling-v3.0-i2v` | silent | sound, with `audio: true` | $0.168 per second silent; $0.252 with sound |
| `google/veo-3.1-fast-generate-001` | sound | silent, with `audio: false` | $0.15 per second with sound; $0.10 silent |
| `spacexai/grok-imagine-video-1.5` | sound (quiet) | silent, with `audio: false` | $0.08 per second either way |
| `minimax/minimax-h3-max`, `minimax/minimax-h3` | sound | none: it makes a sound track whatever it is told, so a request for a silent clip is not sent to it (`limits.sound.can_be_set` is false) | $0.08 per second |

The provider is told about sound only when the state asked for is not the one the model gives by itself, in the field
measured for it. Not measured, so skipped when `audio` is given: `kling-v3` from text, `kling-v2-6`,
and every other video model. A silent Seedance clip costs what one with sound costs: neither
answer carried a cost, and the provider's record of the two generations shows the same charge for both.

## Seedance image to video

`bytedance/seedance-2.5` (through Vercel AI Gateway) is listed for both `text_to_video` and `image_to_video`. They are
separate entries with separate limits:

- **Text to video:** 4 to 15 seconds, at its one verified frame, 854x480 (16:9).
- **Image to video:** 4 to 15 seconds at the 480p tier, as 16:9, 9:16 or 1:1. With no `aspect`, the clip keeps the starting
  picture's own shape. The model itself renders 4 to 30 seconds and up to 1080p; this tool asks at most 15 seconds and
  480p.

Seedance takes its starting picture only as a link it fetches, not as bytes in the request. When a render reaches
Seedance, the server copies the picture beside the task's media and hands Seedance a signed link to that copy
(`/v1/media-input/<token>`). The link expires after 30 minutes (`HR_MEDIA_INPUT_TTL_S`) and names only that copy, and the
copy is deleted with the task.

**A deployment with no public HTTPS address cannot make the link.** That is the usual self-hosted setup: set
`HARNESS_PUBLIC_BASE_URL` to an `https://` address Vercel can reach for Seedance image-to-video to work. Without one,
Seedance is skipped for image-to-video before anything is sent, so nothing is bought, and a request that names it is
refused in words.

Behind the console (`HARNESS_PUBLIC_BASE_URL=https://<your host>/api/harness`), the console's sign-in gate lets
`GET` and `HEAD` of `/api/harness/v1/media-input/` through without a session: the vendor has none, and the link is the
credential. Every other route still needs a session or a key. Measured 2026-12-11 on an instance behind the console:
the vendor fetched two first frames this way and both clips came out; asked with no session, a `POST` to the same
address and the harness list were refused (401).

The starting picture is handed to the vendor as a link that works for 30 minutes. The gateway's own access log masks it
(it keeps only a digest of the link), but a reverse proxy in front of the gateway (Caddy, nginx) keeps its own access log:
drop or mask `/v1/media-input/` there too.

`image_to_video` lists Seedance after the Kling models, so automatic selection is unchanged. Name it with `model` to use
it. A named Seedance request with `from_image` runs on Seedance or is refused; it never becomes a Kling render or a
text-only clip, and a named render that fails after it was billed is not retried on another model.
