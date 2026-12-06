import type { PluginListenerHandle } from "./capacitor-core";

const noopHandle: PluginListenerHandle = {
  remove: async () => {},
};

export const App = {
  addListener: async (
    _eventName: string,
    _listener: (event: never) => void,
  ): Promise<PluginListenerHandle> => noopHandle,
  exitApp: () => {},
  getLaunchUrl: async (): Promise<{ url: string | null }> => ({ url: null }),
  // Listen's native OAuth reads the installed app id; the desktop shell is
  // not a Capacitor app and never has the Android debug id.
  getInfo: async (): Promise<{ id: string; version: string }> => ({
    id: "",
    version: "",
  }),
};
