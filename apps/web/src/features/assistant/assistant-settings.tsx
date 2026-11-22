/**
 * The assistant's part of the Settings page (v0.24): "Your assistant key" and what the
 * assistant may send about the selected project. One lazy chunk, which only the Settings page
 * of a signed-in member loads: a client user has the portal and its own router, and a share
 * link has no session, so neither ever requests it.
 */
import { useEffect } from "react";

import { SETTINGS_DATA_HASH, SETTINGS_KEY_HASH } from "./copy";
import { AssistantKeyCard } from "./key-card";
import { ProjectDataCard } from "./project-data-card";

export default function AssistantSettings() {
  // A link from another page names one of the two cards (`/settings#assistant-key`). The cards
  // arrive after the page, so the browser's own jump to the hash found nothing: do it now.
  useEffect(() => {
    const hash = window.location.hash.slice(1);
    if (hash !== SETTINGS_KEY_HASH && hash !== SETTINGS_DATA_HASH) return;
    document.getElementById(hash)?.scrollIntoView?.({ block: "start" });
  }, []);
  return (
    <>
      <AssistantKeyCard />
      <ProjectDataCard />
    </>
  );
}
