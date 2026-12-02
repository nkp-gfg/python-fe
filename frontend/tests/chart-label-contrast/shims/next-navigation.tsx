export function useSearchParams() {
  return new URLSearchParams();
}

export function usePathname() {
  return "/analytics";
}

export function useRouter() {
  return {
    push() {},
    replace() {},
    back() {},
    prefetch() {},
  };
}
