import { useReducedMotion, type Transition } from "motion/react";

// All animation goes through here: transform and opacity only, ease-out, 200-250 ms,
// ~40 ms stagger. With prefers-reduced-motion, everything is instant and nothing moves.
export const EASE_OUT = [0.16, 1, 0.3, 1] as const;
export const DURATION = 0.22;
export const STAGGER = 0.04;

export function useMotion() {
  const reduce = useReducedMotion() ?? false;
  const t = (delay = 0, duration = DURATION): Transition =>
    reduce ? { duration: 0 } : { duration, ease: EASE_OUT, delay };
  return {
    reduce,
    t,
    /** Fade-and-rise for the i-th item of a list. */
    rise: (i = 0, distance = 8) => ({
      initial: { opacity: 0, y: reduce ? 0 : distance },
      animate: { opacity: 1, y: 0 },
      exit: { opacity: 0, y: reduce ? 0 : -distance / 2 },
      transition: t(i * STAGGER),
    }),
    /** Slide in from the left (comparison table rows, leaving review cards go right). */
    slide: (i = 0) => ({
      initial: { opacity: 0, x: reduce ? 0 : -12 },
      animate: { opacity: 1, x: 0 },
      exit: { opacity: 0, x: reduce ? 0 : 24 },
      transition: t(i * STAGGER),
    }),
    layout: reduce ? { duration: 0 } : { duration: DURATION, ease: EASE_OUT },
  };
}
