import { downloads, SIDESTORE_SOURCE_URL } from "../../lib/downloads";

export interface AppStep {
  text: string;
}

export interface AppPlatform {
  id: string;
  title: string;
  /** The wireframe that stands for this platform in the device row. */
  device: {
    kind: "android" | "iphone" | "desktop" | "terminal";
    label: string;
    sub: string;
  };
  summary: string;
  steps: string[];
  note?: string;
  links: { label: string; url: string }[];
}

const linksFor = (platform: string) =>
  downloads
    .filter((download) => download.platform === platform)
    .map(({ label, url }) => ({ label, url }));

export const apps = {
  meta: {
    title: "Apps · Crate",
    description:
      "Install Crate Listen on Android, iPhone, Mac, Windows and Linux, and how each one stays up to date.",
  },
  eyebrow: "Apps",
  title: "Crate on your devices",
  lede: "Every app connects to a Crate server you run yourself. Install the server first, then pick your device.",
  server: {
    text: "No server yet?",
    linkLabel: "Install Crate on your own machine",
    href: "/install",
  },
  row: {
    label:
      "Crate on Android, iPhone, Mac, Windows and Linux. Each device links to its install steps.",
    title: "Install",
    text: "pick your device",
    aside: "Android · iPhone · Mac · Windows · Linux",
  },
  pending:
    "This build arrives with the next release. The source address will be listed here.",
  platforms: [
    {
      id: "android",
      title: "Android",
      device: { kind: "android", label: "Android", sub: "signed APK" },
      summary:
        "A signed APK from GitHub. Crate updates itself from Settings after the first install.",
      steps: [
        "Download the APK below.",
        "Open it and allow your browser or file manager to install unknown apps when Android asks.",
        "Open Crate and enter the address of your server.",
        "From then on, Crate checks for new versions in Settings and installs them from there. Releases before the updater was added have to be replaced by hand once.",
      ],
      note: "Android Auto is a preview. It needs the app from version 3.6.0. The APK does not come from Google Play, so in Android Auto's settings you tap the version number ten times to turn on developer mode, then enable Unknown sources. In the car you can browse your library, search by voice and play radios and mixes. There is no Downloads section yet, and it has been tried with Android's Desktop Head Unit emulator, not on every car.",
      links: linksFor("Android"),
    },
    {
      id: "ios",
      title: "iPhone and iPad",
      device: { kind: "iphone", label: "iPhone", sub: "SideStore" },
      summary:
        "Installed with SideStore, which signs the app with your own Apple ID. It needs iOS 16.4 or later, it is free, and it takes a little upkeep.",
      steps: [
        "Install SideStore on your iPhone by following its own guide at sidestore.io. You need a computer once, to set it up.",
        "In SideStore, add the Crate source with the address below.",
        "Install Crate from that source.",
        "SideStore renews the app in the background every few days, as long as the phone is on Wi-Fi with its local VPN active. If the app stops opening, open SideStore and refresh it.",
      ],
      note: "A free Apple ID lets you keep three apps installed at once, and SideStore counts as one of them. Apps signed this way expire after seven days unless they are renewed. This is Apple's rule for free accounts, not ours.",
      links: [{ label: "Source address", url: SIDESTORE_SOURCE_URL }],
    },
    {
      id: "macos",
      title: "Mac",
      device: { kind: "desktop", label: "Mac", sub: "zip from GitHub" },
      summary:
        "A zipped app from GitHub. It is not notarized yet, so macOS asks you to confirm it the first time.",
      steps: [
        "Download the build for your Mac: Apple Silicon for M-series chips, Intel for older ones.",
        "Unzip it and move Crate to the Applications folder.",
        "Open Crate. macOS will refuse to open it and say it cannot verify the developer.",
        "Open System Settings, go to Privacy and Security, scroll to Security, choose Open Anyway and enter your password. The button stays available for about an hour after the attempt.",
      ],
      links: linksFor("macOS"),
    },
    {
      id: "windows",
      title: "Windows",
      device: { kind: "desktop", label: "Windows", sub: "installer" },
      summary:
        "An installer from GitHub for now. It is not signed with a Microsoft certificate, so SmartScreen warns you.",
      steps: [
        "Download the installer.",
        "If Windows says it protected your PC, choose More info, then Run anyway.",
        "Follow the installer and open Crate.",
      ],
      links: linksFor("Windows"),
    },
    {
      id: "linux",
      title: "Linux",
      device: { kind: "terminal", label: "Linux", sub: "AppImage, deb, rpm" },
      summary: "An AppImage, or a package for Debian and Fedora families.",
      steps: [
        "AppImage: download it, mark it executable with chmod +x, and run it.",
        "Debian and Ubuntu: install the .deb with your package manager.",
        "Fedora and openSUSE: install the .rpm with your package manager.",
      ],
      links: linksFor("Linux"),
    },
  ] satisfies AppPlatform[],
} as const;
