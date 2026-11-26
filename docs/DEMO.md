# Recording `demo.gif`

The README's first image is the one thing most visitors will actually take in. It has one
job: show that **the agent proposes, and a human decides** — in under twenty seconds,
with no sound and no narration.

## What to record

Telegram on the left of the screen. Nothing else visible — no VS Code, no browser tabs,
no notifications.

| # | Do this | Why it is in the shot |
|---|---|---|
| 1 | Type **`what do I have tomorrow?`** and send | Establishes it is really reading a calendar, not improvising |
| 2 | Let the answer arrive | |
| 3 | Type **`add gym tomorrow at 7am`** and send | The write action |
| 4 | Let the `⚠️ Waiting for approval:` line arrive. **Pause here for a full two seconds** | This is the frame people screenshot. Give it room |
| 5 | Type **`yes`** and send | |
| 6 | Let `Done: …` arrive, then stop | |

Optionally cut to Google Calendar with the event on it for the last two seconds. Only if
it needs no scrolling or clicking to see.

**Do not** record signing in, the `/connect` flow, or anything with a token or email
address on screen. Check the final frames for your own email in a corner before posting.

## Making it

[ScreenToGif](https://www.screentogif.com/) is free and the easiest on Windows.

1. **Recorder** → drag the frame around the Telegram window only.
2. **15 fps.** Higher is wasted on a chat window and triples the file size.
3. Record the steps above. Aim for **15–20 seconds**.
4. In the editor: delete the dead frames while you were typing — nobody needs to watch
   keystrokes. Keep the pause at step 4.
5. **Image → Resize → 800px wide.** GitHub renders READMEs at roughly that width, so
   anything larger is bytes nobody sees.
6. **File → Save as → Gif**, quantizer **Octree**, and tick *Loop*.

## Size

Keep it **under 5 MB**. GitHub will display larger files but they load slowly, and a
README image that appears after the reader has scrolled past has failed.

If it is too big, in order: cut seconds, drop to 12 fps, then narrow to 700px. Do not drop
the colour depth — Telegram's gradients band badly and it starts to look broken rather
than compressed.

## Where it goes

Save it as `docs/demo.gif`. The README already points there:

```markdown
![NOVA proposing a calendar event and creating it only after the user replies yes](docs/demo.gif)
```

Check it on GitHub after pushing — the alt text is what screen readers and a failed image
load both fall back on, so leave it as it is.
