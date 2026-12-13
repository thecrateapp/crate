type InAppNavigator = (path: string) => void;

let registered: InAppNavigator | null = null;

/**
 * Lets code outside React (the API transport) navigate through the router.
 * The provider that owns `useNavigate` registers it; the returned cleanup only
 * clears its own registration.
 */
export function registerInAppNavigator(navigator: InAppNavigator): () => void {
  registered = navigator;
  return () => {
    if (registered === navigator) registered = null;
  };
}

export function getInAppNavigator(): InAppNavigator | null {
  return registered;
}
