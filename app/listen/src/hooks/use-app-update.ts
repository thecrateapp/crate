import { useSyncExternalStore } from "react";

import {
  getAppUpdateState,
  subscribeAppUpdate,
  type AppUpdateState,
} from "@/lib/app-update";

export function useAppUpdate(): AppUpdateState {
  return useSyncExternalStore(subscribeAppUpdate, getAppUpdateState);
}
