export type AppUpdateStatus =
  | "idle"
  | "checking"
  | "available"
  | "downloading"
  | "permission"
  | "upToDate"
  | "error";

export interface AppUpdateState {
  status: AppUpdateStatus;
  supported: boolean;
  inPlace: boolean;
  version: string | null;
  progress: number | null;
  error: string | null;
}

export interface AppUpdateDriver {
  inPlace: boolean;
  check(): Promise<{ version: string } | null>;
  install(onProgress: (fraction: number | null) => void): Promise<void>;
}

// Thrown by a driver when the platform wants the user to allow installing
// updates first (Android "install unknown apps").
export class AppUpdatePermissionRequired extends Error {
  constructor() {
    super("Installing updates is not allowed yet");
    this.name = "AppUpdatePermissionRequired";
  }
}

const INITIAL_STATE: AppUpdateState = {
  status: "idle",
  supported: false,
  inPlace: true,
  version: null,
  progress: null,
  error: null,
};

let driver: AppUpdateDriver | null = null;
let state: AppUpdateState = INITIAL_STATE;
const listeners = new Set<() => void>();

function setState(patch: Partial<AppUpdateState>): void {
  state = { ...state, ...patch };
  listeners.forEach((listener) => listener());
}

function describe(error: unknown): string {
  return error instanceof Error ? error.message : String(error);
}

export function getAppUpdateState(): AppUpdateState {
  return state;
}

export function subscribeAppUpdate(listener: () => void): () => void {
  listeners.add(listener);
  return () => {
    listeners.delete(listener);
  };
}

export function registerAppUpdateDriver(next: AppUpdateDriver): () => void {
  driver = next;
  setState({ ...INITIAL_STATE, supported: true, inPlace: next.inPlace });
  return () => {
    if (driver !== next) return;
    driver = null;
    setState(INITIAL_STATE);
  };
}

export async function checkForAppUpdate(): Promise<void> {
  if (!driver) return;
  if (state.status === "checking" || state.status === "downloading") return;
  const active = driver;
  setState({ status: "checking", error: null });
  try {
    const found = await active.check();
    if (driver !== active) return;
    setState(
      found
        ? { status: "available", version: found.version }
        : { status: "upToDate", version: null },
    );
  } catch (error) {
    if (driver !== active) return;
    setState({ status: "error", error: describe(error) });
  }
}

export async function installAppUpdate(): Promise<void> {
  if (!driver || !state.inPlace) return;
  if (state.status !== "available" && state.status !== "permission") return;
  const active = driver;
  setState({ status: "downloading", progress: 0, error: null });
  try {
    await active.install((progress) => {
      if (driver === active) setState({ progress });
    });
    // Desktop restarts into the new version; on Android the system installer
    // takes over and the user may cancel it, so the update stays on offer.
    if (driver === active) setState({ status: "available", progress: null });
  } catch (error) {
    if (driver !== active) return;
    if (error instanceof AppUpdatePermissionRequired) {
      setState({ status: "permission", progress: null });
      return;
    }
    setState({ status: "error", progress: null, error: describe(error) });
  }
}
