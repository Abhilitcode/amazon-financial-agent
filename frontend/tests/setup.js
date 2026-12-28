import { cleanup } from "@testing-library/react";
import { afterEach, beforeEach, vi } from "vitest";
import { createFakeServer } from "./fakeServer.js";

// Browser features that jsdom (the pretend browser) does not have.
HTMLDialogElement.prototype.showModal = function () {
  this.open = true;
};
HTMLDialogElement.prototype.close = function () {
  this.open = false;
  this.dispatchEvent(new Event("close"));
};
Element.prototype.scrollIntoView = () => {};
window.scrollTo = () => {};
URL.createObjectURL = () => "blob:fake-audio";
URL.revokeObjectURL = () => {};
HTMLMediaElement.prototype.load = () => {};
HTMLMediaElement.prototype.play = async function () {
  this.dispatchEvent(new Event("play"));
};
HTMLMediaElement.prototype.pause = function () {
  this.dispatchEvent(new Event("pause"));
};

beforeEach(() => {
  localStorage.clear();
  sessionStorage.clear();
  window.location.hash = "";
  globalThis.server = createFakeServer();
  vi.stubGlobal("fetch", server.fetch);
});

afterEach(cleanup);
