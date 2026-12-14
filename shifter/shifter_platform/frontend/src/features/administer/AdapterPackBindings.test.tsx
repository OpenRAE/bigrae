import { fireEvent, screen, waitFor } from "@testing-library/react";
import { beforeEach, describe, expect, it } from "vitest";
import { axe } from "vitest-axe";

import type { Adapter } from "@/api/adapters";
import { ApiError } from "@/api/errors";
import { renderRoute } from "@/test/utils";

import { AdapterPackBindings } from "./AdapterPackBindings";
import { mockApiServer } from "@/test/api";

const mockApi = mockApiServer();
const adapter: Adapter = {
  id: "installed-1", organization_uuid: "org-1", state: "ready", manifest_digest: "digest", failure_code: "",
  has_registry_credentials: false,
  manifest: { plugin_id: "example.adapter", version: "2", protocol: "shifter.runtime-plugin/v1",
    worker_image: "registry.example.test/image@sha256:digest", capabilities: ["guest.configure", "guest.verify"],
    required_bindings: ["server"], required_parameters: ["mode"], model_bindings: { participant: "server" } },
};
const digest = `sha256:${"a".repeat(64)}`;
const pack = { id: "example", name: "Example pack", pack_digest: digest, binding: null };
const detail = { ...pack, targets: [{ address: "node.web", os_family: "linux" }] };
const base = "/cms/organizations/org-1/plugin-packs/";

beforeEach(() => {
  mockApi.mockReset();
  mockApi.mockImplementation(async (_url, call) => call.query?.page !== undefined
    ? { count: 1, next: null, previous: null, results: [pack] } : detail);
});

async function fillAssignment() {
  fireEvent.click(await screen.findByRole("button", { name: "Configure Example pack" }));
  fireEvent.change(await screen.findByLabelText("Installed adapter version"), { target: { value: adapter.id } });
  fireEvent.change(screen.getByLabelText("Guest for server"), { target: { value: "node.web" } });
  fireEvent.change(screen.getByLabelText("mode"), { target: { value: "training" } });
}

describe("pack adapter assignments", () => {
  it("requires a current organization file and saves its logical identity", async () => {
    const withFiles = { ...adapter, manifest: { ...(adapter.manifest as object), required_files: ["parameters"] } };
    mockApi.mockImplementation(async (url, call) => url === "/mission-control/files/"
      ? { files: [{ id: 12, uuid: "file-uuid", name: "Synthetic parameters", file_size_bytes: 12,
        original_filename: "parameters.json", created_at: "2026-11-03T00:00:00Z" }] }
      : call.query?.page !== undefined ? { count: 1, next: null, previous: null, results: [pack] } : detail);
    renderRoute(<AdapterPackBindings organization="org-1" adapters={[withFiles]} />);
    await fillAssignment();
    expect(screen.getByRole("button", { name: "Review assignment" })).toBeDisabled();
    expect(await screen.findByRole("option", { name: "Synthetic parameters (12 bytes)" })).toBeInTheDocument();
    fireEvent.change(screen.getByLabelText("File for parameters"), { target: { value: "file-uuid" } });
    expect(screen.getByRole("link", { name: "Manage organization files" })).toHaveAttribute("href", "/mission-control/files/?organization=org-1");
    fireEvent.click(screen.getByRole("button", { name: "Review assignment" }));
    fireEvent.click(screen.getByRole("button", { name: "Save assignment" }));
    await waitFor(() => expect(mockApi).toHaveBeenCalledWith(`${base}example/`, { method: "POST", body: {
      installation_id: adapter.id, pack_digest: digest, enabled: true,
      bindings: { targets: { server: "node.web" }, parameters: { mode: "training" }, image_profiles: {}, file_assets: { parameters: "file-uuid" } },
    } }));
  });

  it("assigns a preparation-only adapter with no guest selectors", async () => {
    const preparation = { ...adapter, manifest: { ...(adapter.manifest as object),
      capabilities: ["provision.prepare"], provisioning_concerns: ["synthetic-values"],
      required_bindings: [], required_parameters: [], model_bindings: {} } };
    renderRoute(<AdapterPackBindings organization="org-1" adapters={[preparation]} />);
    fireEvent.click(await screen.findByRole("button", { name: "Configure Example pack" }));
    fireEvent.change(await screen.findByLabelText("Installed adapter version"), { target: { value: adapter.id } });
    expect(screen.queryByLabelText("Guest for server")).not.toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Review assignment" }));
    fireEvent.click(screen.getByRole("button", { name: "Save assignment" }));
    await waitFor(() => expect(mockApi).toHaveBeenCalledWith(`${base}example/`, { method: "POST", body: {
      installation_id: adapter.id, pack_digest: digest, enabled: true,
      bindings: { targets: {}, parameters: {}, image_profiles: {} },
    } }));
  });

  it("provides accessible guest selectors and confirms the exact pack version before saving", async () => {
    const { container } = renderRoute(<AdapterPackBindings organization="org-1" adapters={[adapter]} />);
    await fillAssignment();
    expect(screen.getByText(/Model access for participant will be delivered to node.web/)).toBeInTheDocument();
    const accessibility = await axe(container, { rules: { "color-contrast": { enabled: false } } });
    expect(accessibility.violations).toEqual([]);
    expect(mockApi.mock.calls.some(([, options]) => options?.method === "POST")).toBe(false);
    fireEvent.click(screen.getByRole("button", { name: "Review assignment" }));
    fireEvent.click(screen.getByRole("button", { name: "Save assignment" }));
    await waitFor(() => expect(mockApi).toHaveBeenCalledWith(`${base}example/`, { method: "POST", body: {
      installation_id: adapter.id, pack_digest: digest, enabled: true,
      bindings: { targets: { server: "node.web" }, parameters: { mode: "training" }, image_profiles: {} },
    } }));
    expect(await screen.findByText("Assignment saved. Existing ranges keep their original adapter.")).toBeInTheDocument();
  });

  it("preserves explicit GCE hardware and boot choices", async () => {
    renderRoute(<AdapterPackBindings organization="org-1" adapters={[adapter]} />);
    await fillAssignment();
    fireEvent.click(screen.getByLabelText("Use an administrator-selected provider image for server"));
    fireEvent.change(screen.getByLabelText("Image reference for server"), {
      target: { value: "projects/example/global/images/arm-guest-v1" },
    });
    fireEvent.change(screen.getByLabelText("Network interface for server"), { target: { value: "GVNIC" } });
    fireEvent.change(screen.getByLabelText("Boot disk interface for server"), { target: { value: "NVME" } });
    fireEvent.click(screen.getByLabelText("Enable Secure Boot for server"));
    fireEvent.click(screen.getByRole("button", { name: "Review assignment" }));
    fireEvent.click(screen.getByRole("button", { name: "Save assignment" }));
    await waitFor(() => {
      const body = mockApi.mock.calls.find(([, options]) => options?.method === "POST")?.[1]?.body as
        | { bindings: { image_profiles: { server: Record<string, unknown> } } }
        | undefined;
      expect(body?.bindings.image_profiles.server).toMatchObject({
        nic_type: "GVNIC", disk_interface: "NVME", enable_secure_boot: false,
      });
    });
  });

  it("lets an administrator bind a machine image and readiness contract", async () => {
    renderRoute(<AdapterPackBindings organization="org-1" adapters={[adapter]} />);
    await fillAssignment();
    fireEvent.click(screen.getByLabelText("Use an administrator-selected provider image for server"));
    fireEvent.change(screen.getByLabelText("Image type for server"), { target: { value: "machine-image" } });
    fireEvent.change(screen.getByLabelText("Image reference for server"), {
      target: { value: "projects/example/global/machineImages/nested-host-v1" },
    });
    fireEvent.change(screen.getByLabelText("Machine type for server"), { target: { value: "e2-standard-8" } });
    fireEvent.change(screen.getByLabelText("Management SSH username for server"), { target: { value: "host-admin" } });
    fireEvent.change(screen.getByLabelText("Participant container for server"), { target: { value: "participant-desktop" } });
    fireEvent.change(screen.getByLabelText("Participant username for server"), { target: { value: "student" } });
    fireEvent.change(screen.getByLabelText("Readiness manifest SHA-256 for server"), { target: { value: "a".repeat(64) } });
    fireEvent.click(screen.getByLabelText("Allow participant public web access (TCP 80/443)"));
    expect(screen.getByRole("button", { name: "Review assignment" })).toBeEnabled();
    fireEvent.click(screen.getByRole("button", { name: "Review assignment" }));
    fireEvent.click(screen.getByRole("button", { name: "Save assignment" }));
    await waitFor(() => {
      const body = mockApi.mock.calls.find(([, options]) => options?.method === "POST")?.[1]?.body as
        | { bindings: { image_profiles: { server: { allow_public_web_egress: boolean } } } }
        | undefined;
      expect(body?.bindings.image_profiles.server.allow_public_web_egress).toBe(true);
    });
  });

  it("lets an administrator bind a preconfigured host from an exact custom image", async () => {
    renderRoute(<AdapterPackBindings organization="org-1" adapters={[adapter]} />);
    await fillAssignment();
    fireEvent.click(screen.getByLabelText("Use an administrator-selected provider image for server"));
    fireEvent.change(screen.getByLabelText("Image reference for server"), {
      target: { value: "projects/example/global/images/nested-host-v1" },
    });
    fireEvent.change(screen.getByLabelText("Bootstrap capability for server"), {
      target: { value: "preconfigured-machine-host" },
    });
    fireEvent.change(screen.getByLabelText("Management SSH username for server"), { target: { value: "host-admin" } });
    fireEvent.change(screen.getByLabelText("Participant container for server"), { target: { value: "participant-desktop" } });
    fireEvent.change(screen.getByLabelText("Participant username for server"), { target: { value: "student" } });
    fireEvent.change(screen.getByLabelText("Readiness manifest SHA-256 for server"), { target: { value: "a".repeat(64) } });
    expect(screen.getByRole("button", { name: "Review assignment" })).toBeEnabled();
  });

  it("clears the GCP web option when switching an assignment to AWS", async () => {
    renderRoute(<AdapterPackBindings organization="org-1" adapters={[adapter]} />);
    await fillAssignment();
    fireEvent.click(screen.getByLabelText("Use an administrator-selected provider image for server"));
    fireEvent.click(screen.getByLabelText("Allow participant public web access (TCP 80/443)"));
    fireEvent.change(screen.getByLabelText("Provider for server"), { target: { value: "aws" } });
    expect(screen.queryByLabelText("Allow participant public web access (TCP 80/443)")).not.toBeInTheDocument();
    fireEvent.change(screen.getByLabelText("Image reference for server"), { target: { value: "ami-12345678" } });
    expect(screen.getByRole("button", { name: "Review assignment" })).toBeEnabled();
    fireEvent.click(screen.getByRole("button", { name: "Review assignment" }));
    fireEvent.click(screen.getByRole("button", { name: "Save assignment" }));
    await waitFor(() => {
      const body = mockApi.mock.calls.find(([, options]) => options?.method === "POST")?.[1]?.body as
        | { bindings: { image_profiles: { server: { provider: string; allow_public_web_egress: boolean } } } }
        | undefined;
      expect(body?.bindings.image_profiles.server).toMatchObject({ provider: "aws", allow_public_web_egress: false });
    });
  });

  it("lets an administrator bind an AWS preconfigured participant host", async () => {
    renderRoute(<AdapterPackBindings organization="org-1" adapters={[adapter]} />);
    await fillAssignment();
    fireEvent.click(screen.getByLabelText("Use an administrator-selected provider image for server"));
    fireEvent.change(screen.getByLabelText("Provider for server"), { target: { value: "aws" } });
    fireEvent.change(screen.getByLabelText("Image reference for server"), { target: { value: "ami-0123456789abcdef0" } });
    fireEvent.change(screen.getByLabelText("Bootstrap capability for server"), {
      target: { value: "preconfigured-machine-host" },
    });
    expect(screen.getByRole("button", { name: "Review assignment" })).toBeDisabled();
    fireEvent.change(screen.getByLabelText("Management SSH username for server"), { target: { value: "host-admin" } });
    fireEvent.change(screen.getByLabelText("Management SSH port for server"), { target: { value: "2222" } });
    fireEvent.change(screen.getByLabelText("Participant container for server"), { target: { value: "participant-desktop" } });
    fireEvent.change(screen.getByLabelText("Participant username for server"), { target: { value: "student" } });
    fireEvent.change(screen.getByLabelText("Readiness manifest SHA-256 for server"), { target: { value: "b".repeat(64) } });
    expect(screen.getByRole("button", { name: "Review assignment" })).toBeEnabled();
    fireEvent.click(screen.getByRole("button", { name: "Review assignment" }));
    fireEvent.click(screen.getByRole("button", { name: "Save assignment" }));
    await waitFor(() => {
      const body = mockApi.mock.calls.find(([, options]) => options?.method === "POST")?.[1]?.body as
        | { bindings: { image_profiles: { server: Record<string, unknown> } } }
        | undefined;
      expect(body?.bindings.image_profiles.server).toMatchObject({
        provider: "aws",
        bootstrap_capability: "preconfigured-machine-host",
        participant_container_name: "participant-desktop",
        participant_readiness_contract: "participant-readiness/v1",
        management_ssh_port: 2222,
      });
    });
  });

  it("lets an administrator bind a prepromoted directory image", async () => {
    renderRoute(<AdapterPackBindings organization="org-1" adapters={[adapter]} />);
    await fillAssignment();
    fireEvent.click(screen.getByLabelText("Use an administrator-selected provider image for server"));
    fireEvent.change(screen.getByLabelText("Image reference for server"), {
      target: { value: "projects/example/global/images/directory-v1" },
    });
    fireEvent.change(screen.getByLabelText("Bootstrap capability for server"), {
      target: { value: "prepromoted-domain-controller" },
    });
    fireEvent.change(screen.getByLabelText("Domain DNS name for server"), { target: { value: "example.test" } });
    fireEvent.change(screen.getByLabelText("Domain NetBIOS name for server"), { target: { value: "EXAMPLE" } });
    expect(screen.getByRole("button", { name: "Review assignment" })).toBeEnabled();
  });

  it("keeps a rejected stale assignment open and shows the server's recovery message", async () => {
    mockApi.mockImplementation(async (_url, options) => {
      if (options?.method === "POST") throw new ApiError(400, { code: "plugin_invalid", message: "The pack changed; reload its current version before saving" });
      return options.query?.page !== undefined ? { count: 1, next: null, previous: null, results: [pack] } : detail;
    });
    renderRoute(<AdapterPackBindings organization="org-1" adapters={[adapter]} />);
    await fillAssignment();
    fireEvent.click(screen.getByRole("button", { name: "Review assignment" }));
    fireEvent.click(screen.getByRole("button", { name: "Save assignment" }));
    expect(await screen.findByText("The pack changed; reload its current version before saving")).toBeInTheDocument();
    expect(screen.getByRole("alertdialog")).toBeInTheDocument();
    expect(screen.queryByText("Assignment saved. Existing ranges keep their original adapter.")).not.toBeInTheDocument();
  });

  it("blocks assignment when the chosen adapter has not passed compatibility checks", async () => {
    renderRoute(<AdapterPackBindings organization="org-1" adapters={[{ ...adapter, state: "checking" }]} />);
    fireEvent.click(await screen.findByRole("button", { name: "Configure Example pack" }));
    await screen.findByLabelText("Installed adapter version");
    expect(screen.getByRole("option", { name: "example.adapter · 2 (checking)" })).toBeDisabled();
    expect(screen.getByRole("button", { name: "Review assignment" })).toBeDisabled();
  });

  it("removes an owned pack after confirmation and reports pending cleanup truthfully", async () => {
    const owned = { ...pack, can_update: true };
    mockApi.mockImplementation(async (_url, options) => {
      if (options?.method === "POST") return { removal_id: "r-1", pack_id: "example", state: "pending", remaining_archives: 1 };
      return options.query?.page !== undefined ? { count: 1, next: null, previous: null, results: [owned] } : detail;
    });
    renderRoute(<AdapterPackBindings organization="org-1" adapters={[adapter]} />);
    fireEvent.click(await screen.findByRole("button", { name: "Remove Example pack" }));
    expect(mockApi.mock.calls.some(([, options]) => options?.method === "POST")).toBe(false);
    fireEvent.click(screen.getByRole("button", { name: "Remove pack" }));
    await waitFor(() => expect(mockApi).toHaveBeenCalledWith("/cms/organizations/org-1/packs/example/removal/", {
      method: "POST", body: { pack_digest: digest },
    }));
    expect(await screen.findByText(/Example pack was removed\. Storage cleanup is pending and retries automatically\./))
      .toBeInTheDocument();
  });

  it("names the references that block removal and keeps the dialog open", async () => {
    const owned = { ...pack, can_update: true };
    mockApi.mockImplementation(async (_url, options) => {
      if (options?.method === "POST") throw new ApiError(409, {
        code: "pack_in_use",
        message: "The pack is still in use by 3 active reference(s): Spring event",
        details: {
          blockers: [
            { kind: "ctf_event", status: "draft", label: "Spring event" },
            { kind: "range", status: "ready", label: null },
          ],
          blocker_count: 3,
        },
      });
      return options.query?.page !== undefined ? { count: 1, next: null, previous: null, results: [owned] } : detail;
    });
    renderRoute(<AdapterPackBindings organization="org-1" adapters={[adapter]} />);
    fireEvent.click(await screen.findByRole("button", { name: "Remove Example pack" }));
    fireEvent.click(screen.getByRole("button", { name: "Remove pack" }));
    expect(await screen.findByText("CTF event: Spring event (draft)")).toBeInTheDocument();
    expect(screen.getByText("Range: details not visible to you (ready)")).toBeInTheDocument();
    expect(screen.getByText("1 more reference not listed.")).toBeInTheDocument();
    expect(screen.getByRole("alertdialog")).toBeInTheDocument();
  });

  it("offers removal only for packs the organization owns", async () => {
    renderRoute(<AdapterPackBindings organization="org-1" adapters={[adapter]} />);
    await screen.findByRole("button", { name: "Configure Example pack" });
    expect(screen.queryByRole("button", { name: "Remove Example pack" })).not.toBeInTheDocument();
  });
});
