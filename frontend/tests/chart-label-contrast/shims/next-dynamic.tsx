import { useEffect, useState, type ComponentType } from "react";

type Loader = () => Promise<ComponentType<unknown> | { default: ComponentType<unknown> }>;

/** Client loader matching the analytics chart import, which resolves a component rather than a module namespace. */
export default function dynamic(loader: Loader) {
  return function DynamicComponent(props: Record<string, unknown>) {
    const [Comp, setComp] = useState<ComponentType<Record<string, unknown>> | null>(null);

    useEffect(() => {
      let cancelled = false;
      loader().then((mod) => {
        const resolved = mod && typeof mod === "object" && "default" in mod ? mod.default : mod;
        if (!cancelled) setComp(() => resolved as ComponentType<Record<string, unknown>>);
      });
      return () => {
        cancelled = true;
      };
    }, []);

    if (!Comp) return null;
    return <Comp {...props} />;
  };
}
