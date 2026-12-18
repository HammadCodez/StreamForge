"use client";

// S02 Account: read only; an admin changes name, email and role (S31).

import Link from "next/link";

import { Page } from "@/components/Shell";
import { Button } from "@/components/ui";
import { useAuth } from "@/lib/auth";
import { ROLE_LABEL } from "@/lib/types";

function Account() {
  const { me, signOut } = useAuth();
  if (!me) return null;
  return (
    <main className="page narrow">
      <h1>Account</h1>
      <dl className="facts">
        <dt>Name</dt>
        <dd>{me.name}</dd>
        <dt>Email</dt>
        <dd>{me.email}</dd>
        <dt>Role</dt>
        <dd>{ROLE_LABEL[me.role]}</dd>
        <dt>University</dt>
        <dd>{me.tenant_name}</dd>
      </dl>
      <div className="row">
        <Link className="btn btn-secondary" href="/account/password">
          Change password
        </Link>
        <Button variant="ghost" onClick={signOut}>
          Sign out
        </Button>
      </div>
    </main>
  );
}

export default function AccountPage() {
  return (
    <Page>
      <Account />
    </Page>
  );
}
