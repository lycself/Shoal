import { useEffect, useState } from "react";
import { api } from "../api";
import { Me, useApp } from "../store";
import { Loading } from "./ui";
import AuthPage, { ForcePasswordPage } from "../pages/AuthPage";

/** Server mode: show the sign-in page until someone is signed in. Desktop mode passes straight through. */
export default function AuthGate({ children }: { children: React.ReactNode }) {
  const [me, setMe] = useState<Me | undefined>(undefined);
  const load = () =>
    api.get<Me>("/me")
      .then((m) => { useApp.setState({ me: m }); setMe(m); })
      // backend not reachable: let the app start and show its own "cannot connect" message
      .catch(() => setMe({ mode: "desktop", user: null }));
  useEffect(() => {
    load();
    const h = () => load();
    window.addEventListener("shoal-auth", h);
    return () => window.removeEventListener("shoal-auth", h);
  }, []);
  if (me === undefined) return <Loading text="正在连接 Shoal…" />;
  if (me.mode === "server" && !me.user) return <AuthPage me={me} onDone={load} />;
  if (me.mode === "server" && me.user?.must_change_password) return <ForcePasswordPage onDone={load} />;
  // a different account signed in: start from a clean app state
  return <>{children}</>;
}
