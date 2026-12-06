---
title: "Privacy policy"
description: "What Crate's apps, installer and website send to the maintainer, what your server's operator can see, and how to export or delete your data."
updated: 2026-12-06
---

Crate is open-source software (AGPL-3.0) for running your own music server, plus the apps that connect to one. Two different parties handle data when you use it, and this policy keeps them apart.

## Who is responsible for what

**The operator of your server** runs the instance you sign in to. They store your account, your listening history and everything in your library, and they decide who can sign up, which optional services are on and how long data is kept. If you run the server yourself, that is you. The Crate project does not receive this data.

**Diego Rin Martín**, who maintains Crate, publishes the apps and the website at cratemusic.app and is responsible for the data described under [What the Crate project receives](#what-the-crate-project-receives). He is also the operator of the instances the project runs, such as `listen.lespedants.org`.

Contact for privacy requests: **privacy@cratemusic.app**.

## What the Crate project receives

**This website.** cratemusic.app is a static site with no analytics, cookies, forms or advertising. It is served through Cloudflare, which processes visitors' IP addresses to deliver and protect it, as described in [Cloudflare's privacy policy](https://www.cloudflare.com/privacypolicy/).

**Error and performance reports.** The published Crate apps (the web app served by the project's images, the Android app and the desktop app) send technical reports to a Sentry account run by the maintainer when something fails or runs slowly. A report can include:

- the error and where in the code it happened, the app version, and the operating system or browser;
- the path of the request that failed, but never its query string, body or cookies;
- the numeric ID of your account on your server, which means nothing outside that server.

Credentials, tokens, sign-in codes, deep links and file-system paths that contain your user name are removed before sending. About one in ten sessions also sends a performance trace. The desktop app's native layer sends even less: no user, no message and no stack trace, only the name of the failing operation.

There is currently no switch in the apps to turn this off. If you build the apps yourself, leave the Sentry address empty and nothing is sent.

**Update checks.** The desktop and Android apps contact github.com a few seconds after they start and then every six hours to see whether a newer version exists, and download it if you ask them to. GitHub receives your IP address as it does for any download. Installing Crate with the install script downloads it from GitHub Releases and pulls images from ghcr.io.

**Google Cast.** If you cast to a Chromecast or a TV, the app loads Google's Cast components from Google's servers. Google handles that traffic under its own policy.

## What your server's operator can see

This describes what the Crate software stores. Your operator may add or remove services.

- **Account:** email, user name, name, password (stored as a hash), avatar, and the city and coordinates if you set a location for concert features.
- **Sessions and devices:** for each sign-in, the IP address, the browser or app (user agent), a device label and when it was last used. For each device, its type, platform and app version, and while you use Crate Connect, the queue and the track playing.
- **Listening history:** every play, with the track, artist, album, when it started and ended, how long you listened, whether you skipped it, and the type of device.
- **Your collection:** playlists, likes, saved albums, ratings, follows, and the concerts you mark.
- **What other people on the same server can see:** your profile, your public playlists, who you follow and who follows you, and your listening statistics. The setting "listed among the instance's top listeners" is on by default and can be turned off in Settings.

Crate does not delete play history or sessions automatically; how long they are kept is up to the operator.

## Services a server can be connected to

An operator can enable these. Ask your operator which ones are on.

- **Sign-in with Google or Apple.** The provider you choose receives the sign-in request and tells the server your account's identifier and email.
- **Music information:** MusicBrainz, Cover Art Archive, Wikipedia and Wikidata, Last.fm, Discogs, fanart.tv, LRCLIB for lyrics and the iTunes search API for artwork. The server asks these about artists and albums in its library.
- **Concerts:** Ticketmaster and setlist.fm.
- **Scrobbling:** Last.fm and ListenBrainz receive your plays only after you connect your own account.
- **AI features:** an operator can connect a language-model provider for things like biographies. Nothing is sent until the operator sets one up.
- **Backups:** an operator can send backups to cloud storage they choose.
- **Estimating a location from an IP address.** For concert suggestions the server can send your IP address, over an unencrypted connection, to ip-api.com to estimate where you are, and keeps the answer for 24 hours.

## Permissions

- **Android:** network access, notifications and a media-playback service so music keeps playing. On Android 12 and earlier the app also declares the system location permissions, which Android ties to finding devices on your local network. Crate's code does not read your device's location. The app can ask to install updates when you choose to update it.
- **iOS:** local network access, to find Cast devices, and audio playback in the background.
- **Desktop:** no special permissions.

The apps do not ask for your camera, microphone or contacts.

## Your choices and rights

In the app, open **Settings**:

- **Export my data** prepares a ZIP of your account, devices, listening history, playlists and the rest of your collection. It stays available for 24 hours.
- **Delete account** signs you out everywhere, revokes your access tokens and disables the account. It does not yet erase everything the server holds about you: the profile record and listening history stay in the server's database until the operator removes them. To have them erased, ask your operator. For the project's own instances, write to privacy@cratemusic.app and your data is erased after you confirm your identity.
- **Devices** and **Sessions** let you sign out any device, and you can change your password at any time.

You can ask the party responsible for your data to access, correct, erase, export or restrict it, and to stop using it, wherever data protection law gives you those rights. For data held by your server, ask your operator. For what the Crate project receives, write to privacy@cratemusic.app. You can also complain to your data protection authority; in Spain that is the Agencia Española de Protección de Datos.

## Children

Crate does not check anyone's age. Operators decide who may create an account on their server.

## Changes

When this policy changes, the date at the top changes too. The full history of the page is in the project's repository at github.com/thecrateapp/crate.
