import "@testing-library/jest-dom/vitest";
import { configure } from "@testing-library/react";

// Unter Last (ganze Suite parallel) brauchen einzelne Übergänge länger als 1 s.
configure({ asyncUtilTimeout: 10000 });
