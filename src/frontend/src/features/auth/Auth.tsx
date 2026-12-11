import React, { PropsWithChildren, useCallback, useEffect, useState } from "react";

import i18n from "@/features/i18n/initI18n";
import { fetchAPI } from "@/features/api/fetchApi";
import { User } from "@/features/auth/types";
import { baseApiUrl } from "../api/utils";
import { APIError } from "../api/APIError";
import { SpinnerPage } from "@/features/ui/components/spinner/SpinnerPage";
import { useConfig } from "@/features/config/ConfigProvider";
import { attemptSilentLogin } from "./silent-login";

export const logout = () => {
  window.location.replace(new URL("logout/", baseApiUrl()).href);
};

export const login = (returnTo?: string) => {
  const url = new URL("authenticate/", baseApiUrl());
  if (returnTo) {
    url.searchParams.set("returnTo", returnTo);
  }
  window.location.replace(url.href);
};

interface AuthContextInterface {
  user?: User | null;
  init?: () => Promise<User | null>;
  refreshUser?: () => Promise<void>;
}

export const AuthContext = React.createContext<AuthContextInterface>({});

export const useAuth = () => React.useContext(AuthContext);

export const Auth = ({ children, redirect }: PropsWithChildren & { redirect?: boolean }) => {
  const { config } = useConfig();
  const [user, setUser] = useState<User | null>();
  const [silentLoginPending, setSilentLoginPending] = useState(false);

  const init = useCallback(async () => {
    try {
      // Also runs on public pages, where a 401 just means anonymous: the
      // branches below decide whether to redirect.
      const response = await fetchAPI(`users/me/`, { skipAuthRedirect: true });
      const data = (await response.json()) as User;
      setUser(data);
      return data;
    } catch (error) {
      if (error instanceof APIError && error.code === 401) {
        if (config.FRONTEND_SILENT_LOGIN_ENABLED && attemptSilentLogin()) {
          setSilentLoginPending(true);
        } else if (redirect) {
          login(typeof window !== "undefined" ? window.location.href : undefined);
        }
      }
      setUser(null);
      return null;
    }
  }, [config.FRONTEND_SILENT_LOGIN_ENABLED, redirect]);

  const refreshUser = async () => {
    void init();
  };

  const shouldRedirectNoAccess = redirect && user?.can_access === false;

  useEffect(() => {
    void init();
  }, [init]);

  useEffect(() => {
    if (shouldRedirectNoAccess) {
      window.location.href = "/no-access";
    }
  }, [shouldRedirectNoAccess]);

  // The saved language wins over the browser one. Kept here rather than in
  // the language picker, which only mounts when the user menu opens.
  useEffect(() => {
    if (user?.language && i18n.language !== user.language) {
      void i18n.changeLanguage(user.language);
    }
  }, [user?.language]);

  if (user === undefined || shouldRedirectNoAccess || silentLoginPending) {
    return <SpinnerPage />;
  }

  return (
    <AuthContext.Provider
      value={{
        user,
        init,
        refreshUser,
      }}
    >
      {children}
    </AuthContext.Provider>
  );
};
