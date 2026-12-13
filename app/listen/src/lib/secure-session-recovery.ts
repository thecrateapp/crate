import { resolveBootLocale } from "@/i18n/boot-locale";
import {
  loadSecureSessionErrorCopy,
  renderSecureSessionError,
} from "@/lib/secure-session-error";
import {
  clearCorruptSecureSession,
  findSecureSessionCorruptError,
  getServerById,
} from "@/lib/server-store";

/**
 * The pre-React recovery screen shown when the native session store fails to
 * boot, shared by the mobile and desktop shells. A damaged record for one
 * server gets an action that signs out of that server only.
 */
export async function renderSecureSessionRecovery(
  root: HTMLElement,
  error: unknown,
): Promise<void> {
  const copy = await loadSecureSessionErrorCopy(resolveBootLocale());
  const corrupt = findSecureSessionCorruptError(error);
  renderSecureSessionError(root, {
    copy,
    corruptServer: corrupt
      ? {
          label: getServerById(corrupt.serverId)?.label ?? corrupt.serverId,
          clear: () => clearCorruptSecureSession(corrupt.serverId),
        }
      : undefined,
  });
}
