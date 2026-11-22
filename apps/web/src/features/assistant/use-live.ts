/**
 * Whether the component is still mounted, for the answer of a request that can arrive later
 * (a turn, a confirmed action). A state update after unmount is work for React; in a test it
 * can run after jsdom's `window` is gone and throw. The panel changes state only while live.
 */
import { useEffect, useRef } from "react";

export function useLive(): { readonly current: boolean } {
  const live = useRef(true);
  useEffect(() => {
    live.current = true;
    return () => {
      live.current = false;
    };
  }, []);
  return live;
}
