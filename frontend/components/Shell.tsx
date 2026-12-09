"use client";

// Top bar, page guard and offline banner (wireframes §2, S90, S93).

import Link from "next/link";
import { usePathname, useRouter } from "next/navigation";
import { useEffect, useState, type ReactNode } from "react";
import { createPortal } from "react-dom";

import { hasRole, useAuth } from "@/lib/auth";
import type { Role } from "@/lib/types";

import { Icon } from "./Icon";
import { NotFound, Spinner } from "./ui";

type NavLink = { href: string; label: string; role: Role };

const LINKS: NavLink[] = [
  { href: "/", label: "Library", role: "viewer" },
  { href: "/studio", label: "Studio", role: "creator" },
  { href: "/admin/users", label: "Admin", role: "admin" },
];

function isActive(pathname: string, href: string): boolean {
  return href === "/" ? pathname === "/" || pathname.startsWith("/watch") : pathname.startsWith(href);
}

function TopBar() {
  const { me, signOut } = useAuth();
  const pathname = usePathname();
  const [menuOpen, setMenuOpen] = useState(false);
  // Close the mobile menu after navigating
  useEffect(() => setMenuOpen(false), [pathname]);
  if (!me) return null;
  const links = LINKS.filter((l) => hasRole(me, l.role));

  const nav = (className: string) => (
    <nav className={className} aria-label="Main">
      {links.map((l) => (
        <Link
          key={l.href}
          href={l.href}
          className="nav-link"
          aria-current={isActive(pathname, l.href) ? "page" : undefined}
        >
          {l.label}
        </Link>
      ))}
    </nav>
  );

  return (
    <header className="topbar">
      <div className="topbar-inner">
        <Link href="/" className="brand">
          StreamForge
        </Link>
        {nav("nav nav-desktop")}
        <div className="topbar-right">
          <span className="tenant">{me.tenant_name}</span>
          <Link href="/account" className="nav-link" aria-current={pathname.startsWith("/account") ? "page" : undefined}>
            <Icon name="user" size={18} />
            <span>{me.name}</span>
          </Link>
        </div>
        <button
          type="button"
          className="menu-button"
          aria-expanded={menuOpen}
          aria-controls="mobile-menu"
          onClick={() => setMenuOpen(true)}
        >
          <Icon name="menu" label="Open menu" />
        </button>
      </div>
      {menuOpen
        ? createPortal(
            <div id="mobile-menu" className="mobile-menu" role="dialog" aria-modal="true" aria-label="Menu">
              <div className="mobile-menu-head">
                <span className="brand">StreamForge</span>
                <button type="button" className="menu-button" onClick={() => setMenuOpen(false)}>
                  <Icon name="close" label="Close menu" />
                </button>
              </div>
              {nav("nav nav-mobile")}
              <nav className="nav nav-mobile" aria-label="Account">
                <Link href="/account" className="nav-link">
                  Account ({me.tenant_name})
                </Link>
                <button type="button" className="nav-link" onClick={signOut}>
                  Sign out
                </button>
              </nav>
            </div>,
            document.body,
          )
        : null}
    </header>
  );
}

/** S93: shown while the browser is offline. */
function OfflineBanner() {
  const [offline, setOffline] = useState(false);
  useEffect(() => {
    const update = () => setOffline(!navigator.onLine);
    update();
    window.addEventListener("online", update);
    window.addEventListener("offline", update);
    return () => {
      window.removeEventListener("online", update);
      window.removeEventListener("offline", update);
    };
  }, []);
  if (!offline) return null;
  return (
    <div className="offline" role="alert">
      <Icon name="offline" size={18} />
      You are offline. Changes will not be saved.
    </div>
  );
}

/**
 * Signed-in page frame. Sends signed-out users to sign in (and back afterwards), forces the
 * first-sign-in password change (D1), and shows S91 for a role that may not see the page.
 * Presentation only: the API refuses the same requests on its own (CLAUDE §7.2).
 */
export function Page({ role = "viewer", children }: { role?: Role; children: ReactNode }) {
  const { me, loading } = useAuth();
  const router = useRouter();
  const pathname = usePathname();

  useEffect(() => {
    if (loading) return;
    if (!me) {
      const here = window.location.pathname + window.location.search;
      router.replace(`/login?next=${encodeURIComponent(here)}`);
    } else if (me.must_change_password && pathname !== "/account/password") {
      router.replace("/account/password?first=1");
    }
  }, [loading, me, pathname, router]);

  if (loading || !me) {
    return (
      <div className="page-loading">
        <Spinner label="Loading" />
      </div>
    );
  }
  return (
    <>
      <OfflineBanner />
      <TopBar />
      {hasRole(me, role) ? children : <NotFound />}
    </>
  );
}
