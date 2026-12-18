import { loadListenCatalog, type ListenCatalog } from "@/i18n/catalog-loader";
import { LISTEN_FALLBACK_LOCALE, type ListenLocale } from "@/i18n/locales";

/**
 * Copy for the pre-React recovery screen. It renders before i18next exists,
 * so it reads the catalogs directly with the locale detected at boot.
 */
export interface SecureSessionErrorCopy {
  title: string;
  message: string;
  retry: string;
  corruptMessage: string;
  clear: string;
  clearFailed: string;
}

const COPY_KEYS: Record<keyof SecureSessionErrorCopy, string> = {
  title: "secureSession.title",
  message: "secureSession.message",
  retry: "secureSession.retry",
  corruptMessage: "secureSession.corruptMessage",
  clear: "secureSession.clear",
  clearFailed: "secureSession.clearFailed",
};

function copyFrom(
  catalog: ListenCatalog,
  fallback: ListenCatalog,
): SecureSessionErrorCopy {
  return Object.fromEntries(
    Object.entries(COPY_KEYS).map(([field, key]) => [
      field,
      catalog[key] ?? fallback[key] ?? "",
    ]),
  ) as unknown as SecureSessionErrorCopy;
}

export async function loadSecureSessionErrorCopy(
  locale: ListenLocale,
): Promise<SecureSessionErrorCopy> {
  const fallback = await loadListenCatalog(LISTEN_FALLBACK_LOCALE);
  try {
    return copyFrom(await loadListenCatalog(locale), fallback);
  } catch {
    return copyFrom(fallback, fallback);
  }
}

export interface SecureSessionErrorOptions {
  copy: SecureSessionErrorCopy;
  /** Present when one server's stored session is unreadable. */
  corruptServer?: {
    label: string;
    clear: () => Promise<void>;
  };
  reload?: () => void;
}

function element<K extends keyof HTMLElementTagNameMap>(
  tag: K,
  className: string | null,
  text?: string,
): HTMLElementTagNameMap[K] {
  const node = document.createElement(tag);
  if (className) node.className = className;
  if (text !== undefined) node.textContent = text;
  return node;
}

function withServer(template: string, server: string): string {
  return template.split("{server}").join(server);
}

export function renderSecureSessionError(
  root: HTMLElement,
  {
    copy,
    corruptServer,
    reload = () => window.location.reload(),
  }: SecureSessionErrorOptions,
): void {
  const main = element("main", "listen-secure-session-error");
  const section = element("section", "listen-secure-session-error__content");
  const message = element(
    "p",
    "listen-secure-session-error__message",
    corruptServer
      ? withServer(copy.corruptMessage, corruptServer.label)
      : copy.message,
  );
  const actions = element("div", "listen-secure-session-error__actions");
  const retry = element(
    "button",
    "listen-secure-session-error__retry",
    copy.retry,
  );
  retry.type = "button";
  retry.addEventListener("click", () => reload());

  if (corruptServer) {
    const clear = element(
      "button",
      "listen-secure-session-error__clear",
      withServer(copy.clear, corruptServer.label),
    );
    clear.type = "button";
    clear.addEventListener("click", () => {
      clear.disabled = true;
      retry.disabled = true;
      void corruptServer.clear().then(reload, () => {
        message.textContent = copy.clearFailed;
        clear.disabled = false;
        retry.disabled = false;
      });
    });
    actions.append(clear);
  }
  actions.append(retry);
  section.append(element("h1", null, copy.title), message, actions);
  main.append(section);
  root.replaceChildren(main);
}
