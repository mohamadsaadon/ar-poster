import { defineConfig } from "vite";

export default defineConfig({
  base: "./",
  build: {
    lib: {
      entry: "scanner-inference-entry.js",
      name: "ScannerInference",
      formats: ["iife"],
      fileName: () => "inferencejs.bundle.js"
    },
    outDir: "scanner-build",
    emptyOutDir: true,
    rollupOptions: {
      output: {
        inlineDynamicImports: true
      }
    }
  }
});
