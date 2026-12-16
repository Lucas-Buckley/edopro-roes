import { defineConfig } from "vite";
import react from "@vitejs/plugin-react";

export default defineConfig(({ mode }) => {
  const isWebBuild =
    mode === "web" || process.env.VITE_STUDIO_MODE === "web";

  return {
    base: isWebBuild ? "./" : "/",
    plugins: [react()],
    worker: {
      format: "es",
    },
    define: isWebBuild
      ? {
          "import.meta.env.VITE_STUDIO_MODE": JSON.stringify("web"),
        }
      : undefined,
    server: {
      host: "127.0.0.1",
      port: 5173,
      proxy: {
        "/api": {
          target: "http://127.0.0.1:8765",
          changeOrigin: false,
        },
      },
    },
    build: {
      outDir: isWebBuild ? "dist-web" : "dist",
      emptyOutDir: true,
      sourcemap: false,
    },
  };
});
