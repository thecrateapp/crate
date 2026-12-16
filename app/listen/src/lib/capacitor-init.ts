import {
  consumeOAuthCallbackUrl,
  retryPendingNativeOAuthCallback,
  storePendingOAuthProviderError,
} from "@/lib/capacitor-oauth";
import { isIosRuntime, isNative, platform } from "@/lib/capacitor-runtime";

let viewportFallbackInitialized = false;
let keyboardInitialized = false;
let initializationPromise: Promise<string | null> | null = null;

function setViewportHeightVar() {
  if (typeof window === "undefined") return;
  document.documentElement.style.setProperty(
    "--listen-viewport-height",
    `${window.innerHeight}px`,
  );
}

function initViewportHeightFallback() {
  if (
    viewportFallbackInitialized ||
    !isIosRuntime ||
    typeof window === "undefined"
  )
    return;
  viewportFallbackInitialized = true;
  setViewportHeightVar();
  window.addEventListener("resize", setViewportHeightVar, { passive: true });
  window.addEventListener(
    "orientationchange",
    () => {
      requestAnimationFrame(setViewportHeightVar);
    },
    { passive: true },
  );
}

function setKeyboardHeight(height: number) {
  document.documentElement.style.setProperty(
    "--listen-keyboard-height",
    `${Math.max(0, height)}px`,
  );
  document.documentElement.toggleAttribute("data-keyboard-open", height > 0);
  window.dispatchEvent(
    new CustomEvent("crate:keyboard-change", { detail: { height } }),
  );
}

function scrollFocusedInputIntoView() {
  const activeElement = document.activeElement;
  if (!(activeElement instanceof HTMLElement)) return;
  if (
    !activeElement.matches("input, textarea, select, [contenteditable='true']")
  )
    return;
  activeElement.scrollIntoView({
    block: "center",
    inline: "nearest",
    behavior: "smooth",
  });
}

async function initKeyboardHandling() {
  if (keyboardInitialized || platform !== "ios") return;
  keyboardInitialized = true;
  const { Keyboard, KeyboardResize, KeyboardStyle } = await import(
    "@capacitor/keyboard"
  );

  try {
    await Keyboard.setStyle({ style: KeyboardStyle.Dark });
    await Keyboard.setResizeMode({ mode: KeyboardResize.Body });
    await Keyboard.setAccessoryBarVisible({ isVisible: false });
    await Keyboard.setScroll({ isDisabled: false });
  } catch {
    // Keyboard APIs are iOS-only and best-effort across Capacitor shells.
  }

  void Keyboard.addListener("keyboardWillShow", ({ keyboardHeight }) => {
    setKeyboardHeight(keyboardHeight);
    requestAnimationFrame(scrollFocusedInputIntoView);
  });
  void Keyboard.addListener("keyboardWillHide", () => {
    setKeyboardHeight(0);
    requestAnimationFrame(setViewportHeightVar);
  });
}

/** Dispatched by the iOS BridgeViewController for a left-edge back swipe. */
export const IOS_BACK_GESTURE_EVENT = "crate:native-back-gesture";

/**
 * One path for every native back request (Android back button, iOS edge
 * swipe): open overlays such as the player and its sheets intercept
 * `crate:native-back` first; otherwise the SPA goes back in its own history,
 * and only when there is none does the platform exit (Android) or ignore it.
 */
function routeNativeBack(canGoBack: boolean, exit: (() => void) | null) {
  const nativeBackEvent = new CustomEvent("crate:native-back", {
    cancelable: true,
  });
  window.dispatchEvent(nativeBackEvent);
  if (nativeBackEvent.defaultPrevented) return;

  if (canGoBack) {
    window.history.back();
  } else {
    exit?.();
  }
}

async function initializeCapacitor(): Promise<string | null> {
  initViewportHeightFallback();
  if (!isNative) return null;
  const [{ App }, { Network }, { StatusBar }] = await Promise.all([
    import("@capacitor/app"),
    import("@capacitor/network"),
    import("@capacitor/status-bar"),
  ]);
  await initKeyboardHandling();

  try {
    await applyNativeStatusBarStyle();
    await StatusBar.setOverlaysWebView({ overlay: true });
    if (platform === "android") {
      await StatusBar.setBackgroundColor({ color: "#00000000" });
    }
  } catch {
    // Silently ignore — status bar API may not be available in all contexts
  }

  App.addListener("backButton", ({ canGoBack }) => {
    routeNativeBack(canGoBack, () => App.exitApp());
  });
  if (platform === "ios") {
    // The iOS shell recognizes the left-edge swipe natively and forwards it
    // here instead of letting WebKit traverse history on its own.
    window.addEventListener(IOS_BACK_GESTURE_EVENT, (event) => {
      const detail = (event as CustomEvent<{ canGoBack?: unknown }>).detail;
      // iOS apps never exit themselves; with no history the swipe does nothing.
      routeNativeBack(detail?.canGoBack === true, null);
    });
  }

  App.addListener("appUrlOpen", ({ url }) => {
    void consumeOAuthCallbackAndNotify(url);
  });

  App.addListener("pause", () => {
    window.dispatchEvent(new CustomEvent("crate:app-paused"));
  });

  App.addListener("resume", () => {
    window.dispatchEvent(new CustomEvent("crate:app-resumed"));
    void retryPendingOAuthExchange();
  });

  let launchUrl: string | null = null;
  try {
    launchUrl = (await App.getLaunchUrl())?.url ?? null;
  } catch {
    // Ignore launch URL failures
  }

  if (launchUrl) {
    void consumeLaunchOAuthAndRetry(launchUrl);
  } else {
    void retryPendingOAuthExchange();
  }

  Network.addListener("networkStatusChange", (status) => {
    console.log(
      "[capacitor] network:",
      status.connected ? "online" : "offline",
    );
    if (status.connected) {
      window.dispatchEvent(new CustomEvent("crate:network-restored"));
      void retryPendingOAuthExchange();
    }
  });

  return null;
}

async function consumeOAuthCallbackAndNotify(url: string): Promise<void> {
  const result = await consumeOAuthCallbackUrl(url);
  if (result.handled && result.providerError) {
    storePendingOAuthProviderError();
    window.dispatchEvent(new CustomEvent("crate:oauth-provider-error"));
    return;
  }
  if (result.handled && !result.cancelled) {
    window.dispatchEvent(new CustomEvent("crate:auth-token-received"));
  }
}

async function consumeLaunchOAuthAndRetry(url: string): Promise<void> {
  await consumeOAuthCallbackAndNotify(url);
  await retryPendingOAuthExchange();
}

async function retryPendingOAuthExchange(): Promise<void> {
  const result = await retryPendingNativeOAuthCallback();
  if (result.handled) {
    window.dispatchEvent(new CustomEvent("crate:auth-token-received"));
  }
}

export async function applyNativeStatusBarStyle(): Promise<void> {
  if (!isNative) return;

  try {
    const { StatusBar, Style } = await import("@capacitor/status-bar");
    await StatusBar.setStyle({
      style: Style.Dark,
    });
  } catch {
    // Native status-bar support is best-effort across Capacitor shells.
  }
}

export function initCapacitor(): Promise<string | null> {
  if (!initializationPromise) {
    initializationPromise = initializeCapacitor();
  }
  return initializationPromise;
}
