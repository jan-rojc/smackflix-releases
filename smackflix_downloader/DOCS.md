# Smackflix Downloader

Downloads the movies and series you pick on the phone into the home library,
even while every PC is off. PCs whose Smackflix library folder is this
library play from it over the network.

## Setup

1. Mount the drive into Home Assistant's media folder (see the Smackflix
   home server guide). It shows up as `/media/<partition name>`.
2. Set **library_folder** to a folder on that drive, for example
   `/media/HDD/Smackflix`. The Downloader creates it and writes a small
   `.smackflix-library` file into it. It never downloads into a folder
   without that file, so a drive that is not mounted never fills the SD card.
3. Start the app and open the **Log** tab. It shows a code: open
   google.com/device on your phone or PC, enter the code and pick the Google
   account you use in Smackflix.
4. Home Assistant then offers to set up the Smackflix Assistant integration,
   if it is installed.

On each PC, set the Smackflix downloads folder to
`\\homeassistant\media\<partition name>\Smackflix`. Downloads for those PCs
then go to the Downloader by themselves.

## Options

- **library_folder**: where downloads go, on the mounted drive.
- **name**: how the phone and the PCs call this Downloader.

## Without Home Assistant

```sh
docker run -d --name smackflix-downloader --network host \
  -v /srv/smackflix-data:/data \
  -v /mnt/drive/Smackflix:/library \
  ghcr.io/jan-rojc/smackflix-downloader
docker logs -f smackflix-downloader
```

The sign-in code shows in the log.
