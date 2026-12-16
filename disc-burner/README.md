# CD Wizard 69

A keyboard-driven, retro terminal app for burning audio CDs and making and backing up data CDs and DVDs on Ubuntu. Browse folders, add files or whole folders, or paste a path directly. The status pulse and operation animations keep the screen active while the app works.

## Run

On this server, run `cdwizard69` from any directory.

For music that plays in a standard CD player, add individual audio files to
the numbered burn list. Press **Tab**, select a track with Up/Down, and use
**[** to move it up or **]** to move it down. The selection follows the track.
Press **A**, choose a writer with a blank CD-R (the HP DVD-RAM drive is
`/dev/sr1` here), and enter a requested speed such as `16` or press Enter for automatic speed.
The drive and media determine the actual speed. At the confirmation prompt,
enter `P` to preview any track from the prepared disc image. Type `BURN` to
write and finalize the disc or press Esc to return to the list.

Before confirmation, the app checks sample and true peaks after conversion to
44.1 kHz stereo. If either reaches 0 dB, it turns down the whole track to
target −1 dB before encoding to 16-bit PCM. The GUI and standalone command
report each affected filename and reduction in dB, or say that no correction
was needed. This preserves dynamics and leaves original files untouched.
It cannot undo distortion already present in a recording.

Audio CDs require FFmpeg and wodim. Use up to 99 tracks of at least four
seconds each. Players with CD-Text support can display titles derived from
filenames. The standalone command `cdwizard69-audio "01 Song.mp3" "02 Song.mp3"`
also works. Enter a new order such as `2 1` or press Enter to accept the
displayed order. Add `--check` to prepare tracks without writing.

```bash
sudo apt install xorriso
python3 /home/aidensmith/obaffle/disc-burner/disc_burner.py --check
python3 /home/aidensmith/obaffle/disc-burner/disc_burner.py
```

On this PC, `xorriso` is also installed under `~/.local/opt/disc-burner`, so the app can run without the `apt` step. Use a terminal at least 62 columns by 14 rows. Your user must have write access to the optical drive (the `cdrom` group on Ubuntu). The app only lists optical drives; it cannot target a hard drive.

## Listen and verify

- **Preview without a disc.** Tab to the write set, select a file and press
  `L`. Enter a start time like `1:20` or press Enter for the beginning.
  Press Enter again to play through FFplay (Esc stops playback), or enter
  a new WAV path such as `~/preview.wav` to listen on another device.
  The preview runs to the end of that track. Relative paths use the current
  browser folder. Existing files are never overwritten.
- **After a burn**, leave the disc in the drive. CD Wizard reads the audio back
  and compares it with the prepared image. Esc during read-back stops verification.
  A failed or cancelled check leaves the CD finalized.
- **For an existing CD**, add all the original files in disc order, press `V`
  on the main screen and choose the drive. This only reads the disc.
  Verification requires FFprobe and FFmpeg with libcdio support and temporary
  space for both the image and read-back (about 1.7 GB for an 80-minute disc).
  If the drive has stale track information, reinsert the disc and retry.

The comparison checks track timing and audio samples. A constant drive offset
may leave a few frames at one end unchecked. The report identifies these or
the first difference by track and time. Different source versions, order or
conversion settings (including older burns without peak protection) can also
cause differences. A match means this drive recovered the expected audio.
Listen to the converted preview at the same timestamp to check for noise
already present in the image.

Standalone examples (all except the last are read-only with respect to the CD):

```bash
cdwizard69-audio --preview 1 --start 1:20 --output ~/preview.wav "Song.mp3"
cdwizard69-audio --verify "First.mp3" "Second.mp3"
cdwizard69-audio --speed 16 "First.mp3" "Second.mp3"
```

## Keys

| Key | Action |
| --- | --- |
| Up / Down | Move through files or the burn list |
| Enter | Open a folder, or add the selected file |
| Space | Add the selected file or whole folder |
| Backspace | Go to the parent folder |
| P | Paste a file or folder path |
| Tab | Switch between browser and burn list |
| D | Remove the selected burn-list item |
| I | Inspect the inserted disc and list its contents |
| K | Back up the inserted data disc to an ISO file |
| Shift+J | Open Jellyfin import |
| [ / ] | Move the selected burn-list item up / down |
| L | Preview or export the selected converted track |
| V | Compare an existing audio CD with the write set from the main screen |
| A | Choose speed, preview, burn and verify an audio CD |
| B | Burn a data CD or DVD |
| E | Select a drive and eject its disc |
| T | Select a drive and close its tray |
| H | Show or hide hidden files |
| R | Refresh the browser |
| Q | Quit |

`LIBRARY / dropbox-site/data/library` is a shortcut at the top of the file browser. Press `Enter` or `Space` on it to open `/home/aidensmith/obaffle/dropbox-site/data/library/` and select files to burn.

## Import into Jellyfin

Insert a disc and press uppercase `J`. Choose **1** for the first title of an unencrypted video DVD (requires FFmpeg with the `dvdvideo` demuxer), **2** to copy a data disc's files and folders, or **3** to import all titles from a DVD or Blu-ray using MakeMKV and a compatible drive. Select the drive, then enter a folder name or press Enter to use the disc label.

The app copies the disc locally into `jellyfin/library/Movies/`. Jellyfin indexes completed imports through its Movies library at `/media/Movies`. It displays supported media, while other files remain available in the imported folder on disk. Data discs can be mounted through UDisks or read directly with `xorriso` if they use ISO 9660. If a UDF-only data disc cannot be auto-mounted, mount it read-only and retry. Audio CDs are outside this workflow.

## Back up a disc

Browse to the folder where you want the backup and press `K`. Select the drive, review the disc, and press `Enter`. At the destination prompt, press `Enter` to save into the current folder with a name based on the disc label. You can also type or paste an existing folder path or a new `.iso` file path. The app will never overwrite an existing file. Press `Esc` during copying to cancel.

The backup reads the data disc with `xorriso`, checks for unreadable sectors, and opens the resulting ISO to confirm that its file list matches the disc. An incomplete or failed backup is removed. Audio CDs and unreadable/non-ISO discs are not supported by this backup feature.

The disc inspector shows the media type, write state, free space, volume label, and files on a readable data disc. Press `V` there for a full read-only surface scan; this can take several minutes on a large disc. A file listing checks the catalogue, while the surface scan checks data blocks for read errors.

Before a data-disc burn, the app inspects the disc and explains what will happen:

- Blank recordable disc: type `BURN` after the ISO is built.
- Written rewritable disc: previous contents will be removed from the disc's directory; type `ERASE` to confirm. This is a quick erase and is not a secure wipe.
- Written once-recordable disc, read-only disc, or unrecognizable media: burning is blocked. Insert a blank recordable disc.

The app builds a temporary ISO and checks its size against the disc's reported capacity. It inspects the disc again before confirmation and immediately before writing in case the media changed. A successful inspection cannot guarantee that a future write will succeed. The data-disc action does not create bootable discs.
