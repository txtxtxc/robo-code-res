"""MCP 应用工厂：注册 vision_assist 的 7 个工具，实现全在 ``tools``。

工具面刻意保持窄而直：
    体检 1 个（va_capabilities）、本地几何 4 个（slots/stock/hand/menu）、
    guard 只读钩子 1 个（va_guard_status）。
docstring 就是模型看到的描述，英文 ASCII，三段式 Purpose / Limitations / Use when。

physbrain 依赖点（stock 牌子确认 / menu 歧义顾问）都在参数里显式开启，
默认关闭：本地几何是确定性判据，顾问只做补充，不改变本地结论。
"""

from __future__ import annotations

from typing import Any

from . import tools
from .config import Config
from .physbrain_client import PhysbrainClient


def build_server(cfg: Config, client: PhysbrainClient | None):
    """Build the MCP app bound to ``cfg``/``client`` (transport is started by the caller)."""
    from .mcp_compat import build_app

    app = build_app("vision_assist")

    @app.tool()
    def va_capabilities() -> Any:
        """Report vision modules, hand model, physbrain link, guard hook state and tools.

        Purpose:
            Scope discovery before calling anything else: which local modules actually
            imported (numpy/Pillow/mediapipe), whether hand_landmarker.task is present,
            whether physbrain_mcp is reachable (cached probe), and whether a guard
            decision file is being written.

        Limitations:
            The physbrain probe is one cheap call with a short timeout, cached for a few
            seconds; "unreachable" can also mean the model machine is off. Module
            presence does not prove a camera is streaming.

        Use when:
            First call of a session, and again after any tool error to see which
            dependency is actually missing instead of guessing.
        """
        return tools.capabilities(cfg, client)

    @app.tool()
    def va_slots(
        image_path: str,
        blank_path: str = "",
        session_path: str = "",
        slots: list[str] | None = None,
        prefer: str = "rightmost",
        debug_image_path: str = "",
    ) -> Any:
        """Judge which fixed placement slots are empty in the current frame.

        Purpose:
            Differencing against a blank reference frame: any region that differs enough
            is occupied. Pure local numpy, tens of milliseconds, no calibration needed.

        Arguments:
            image_path: current frame (must be inside the configured allow_dirs).
            blank_path: blank reference frame; optional when session_path carries one.
            session_path: optional session JSON (from va_menu_init) with slot boxes and
                the blank image path; slot boxes are auto-scaled to the current frame.
            slots: alternative to session: box specs "x0,y0,x1,y1", all values <= 1 mean
                normalised. Left to right ids are assigned automatically.
            prefer: which empty slot to suggest, "rightmost" (default) or "leftmost".
            debug_image_path: optional output path for an annotated image (inline too).

        Limitations:
            Frames must come from the same camera, resolution and viewpoint as the blank
            frame; a moved camera turns the blank diff into noise. Hands and bottles look
            the same to this check: it reports occupancy, not what the object is.

        Use when:
            Deciding where to place an object, or checking whether a slot is still empty
            before moving.
        """
        return tools.slots_check(
            cfg, image_path=image_path, blank_path=blank_path,
            session_path=session_path, slots=slots or (), prefer=prefer,
            debug_image_path=debug_image_path,
        )

    @app.tool()
    def va_stock(
        image_path: str,
        roi: str = "",
        blank_path: str = "",
        columns: int = 0,
        confirm_brands: bool = False,
        brands: str = "可口可乐,雪碧,芬达",
        debug_image_path: str = "",
    ) -> Any:
        """Locate stock-shelf items by hue, optionally confirming brands via physbrain.

        Purpose:
            Answers how many items are on the shelf, where each one is, and (best effort)
            which brand each is, using saturated-colour blobs plus connected components.

        Arguments:
            image_path: shelf frame (inside allow_dirs).
            roi: optional region "x0,y0,x1,y1" (normalised if all values <= 1).
            blank_path: optional empty-shelf frame; items that differ from it but match
                no brand colour are still reported (from="diff").
            columns: optionally split the ROI into N columns and mark occupancy.
            confirm_brands: when true, one physbrain locate call per brand maps points
                into item boxes; results are advisory and never override hue labels.
            brands: comma-separated brand names used for the physbrain probe.
            debug_image_path: optional annotated output image (also returned inline).

        Limitations:
            Brand labels are hue guesses: cola red and fanta orange are only ~25 degrees
            apart and may print null with a note instead of guessing. Position and
            presence are reliable; brand is a hint. physbrain confirmation costs one
            model call per brand and can misground empty shelves.

        Use when:
            Auditing the shelf before a restock, or finding an item id to reference.
        """
        return tools.stock_scan(
            cfg, client, image_path=image_path, roi=roi, blank_path=blank_path,
            columns=columns, confirm_brands=confirm_brands, brands=brands,
            debug_image_path=debug_image_path,
        )

    @app.tool()
    def va_hand(
        image_path: str,
        max_hands: int = 2,
        conf: float = 0.10,
        debug_image_path: str = "",
    ) -> Any:
        """Detect hands and return all 21 landmarks per hand (hand/1 contract).

        Purpose:
            Full hand keypoints for safety and interaction logic: bbox, fingertips,
            skeleton. Unlike the menu judge (which keeps only landmark 8), this exposes
            everything, so callers can ask "is a hand inside this region".

        Arguments:
            image_path: input frame (inside allow_dirs).
            max_hands: 1-4, default 2.
            conf: MediaPipe detection threshold; 0.10 default is deliberately low so
                partially cropped hands are not silently dropped.
            debug_image_path: optional skeleton overlay output (also returned inline).

        Limitations:
            Requires mediapipe plus hand_landmarker.task; errors say exactly which is
            missing. Landmarks are 2D pixel positions with relative depth z, not metric
            coordinates. No hand returns ok=true with n_hands=0.

        Use when:
            Deciding whether a person reached into the workspace, or locating fingertips
            for pointing UIs.
        """
        return tools.hand_landmarks(
            cfg, image_path=image_path, max_hands=max_hands, conf=conf,
            debug_image_path=debug_image_path,
        )

    @app.tool()
    def va_menu_init(
        blank_image_path: str,
        session_out_path: str,
        brands: str = "可口可乐,雪碧,芬达",
        slots: list[str] | None = None,
        manual_cards: list[str] | None = None,
        n_cards: int = 0,
    ) -> Any:
        """Calibrate a menu session from a blank frame and write the session JSON.

        Purpose:
            One-time setup per camera position: find the three brand cards (or take
            manual boxes), record slot boxes, and persist everything as session/1 JSON.

        Arguments:
            blank_image_path: empty-table frame with the cards visible.
            session_out_path: where to write session JSON (inside allow_dirs).
            brands: comma-separated card names, left to right.
            slots: optional placement-slot boxes "x0,y0,x1,y1" stored with the session
                so va_slots can run from the session alone.
            manual_cards: optional card boxes in left-to-right order; use when
                perspective flattens the cards and auto-detection is unreliable.
            n_cards: expected card count, default = number of brands.

        Limitations:
            The session is bound to this camera position and aspect ratio; a moved
            camera needs a fresh init. Auto-detection needs three saturated, separated
            cards; warnings in the output flag too-small gaps or edge-truncated cards.

        Use when:
            After installing or re-aiming the head camera, before the first
            va_menu_judge call.
        """
        return tools.menu_init(
            cfg, blank_image_path=blank_image_path, session_out_path=session_out_path,
            brands=brands, slots=slots or (), manual_cards=manual_cards or (),
            n_cards=n_cards,
        )

    @app.tool()
    def va_menu_judge(
        session_path: str,
        image_path: str,
        consult_physbrain: bool = False,
        debug_image_path: str = "",
    ) -> Any:
        """Judge which menu card a pointing fingertip selects.

        Purpose:
            Turns "the customer points at a card" into a card id / brand: detect the
            fingertip, compare against live card positions, return unique/ambiguous/
            unknown with evidence.

        Arguments:
            session_path: session JSON from va_menu_init.
            image_path: current frame (inside allow_dirs).
            consult_physbrain: when true and the verdict is ambiguous/unknown, also ask
                physbrain where the pointing fingertip is; advisory only, the local
                verdict is returned unchanged.
            debug_image_path: optional overlay image (also returned inline).

        Limitations:
            "unique" means the fingertip is inside a card box or clearly nearest to one;
            "ambiguous" / "unknown" are honest refusals, not errors. The session camera
            position must match; aspect mismatches are rejected instead of silently
            rescaled. A fingertip cut off by the frame lowers reliability.

        Use when:
            Taking an order from a pointing gesture, or testing menu geometry after a
            camera change.
        """
        return tools.menu_judge(
            cfg, client, session_path=session_path, image_path=image_path,
            consult_physbrain=consult_physbrain, debug_image_path=debug_image_path,
        )

    @app.tool()
    def va_guard_status() -> Any:
        """Read the reserved guard decision file (read-only; never commands motion).

        Purpose:
            Integration seam for the workspace-intrusion guard, which is NOT installed
            with this service yet. An external guard process writes guard/1 JSON to the
            configured decision file; this tool reports installed/fresh/gate/action with
            staleness warnings.

        Limitations:
            Read-only by design: this service never writes decisions, never calls
            hold()/disarm(), never starts the guard. A missing file means "not installed"
            and is normal. A stale file must be treated as no decision, not as CLEAR.

        Use when:
            Checking whether a guard is running and what it last decided; after wiring a
            guard, poll this before motion in guarded phases.
        """
        return tools.guard_status(cfg)

    return app
