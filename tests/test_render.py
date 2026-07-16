import numpy as np

from plugin_scanner.render import fit_to_view, render_to_rgba, write_png


def test_fit_to_view_centers_and_scales_a_cube():
    # An axis-aligned cube from (0,0,0) to (10,10,10) in model space.
    positions = np.array(
        [[x, y, z] for x in (0, 10) for y in (0, 10) for z in (0, 10)],
        dtype=np.float32,
    )
    viewed = fit_to_view(positions)
    # Every coordinate must land inside the [-1, 1] cube after the
    # three-quarter elevated rotation + bounding-box-fit scale.
    assert viewed.shape == positions.shape
    assert np.all(viewed >= -1.0001)
    assert np.all(viewed <= 1.0001)
    # Some point must actually reach close to the view volume's edge --
    # otherwise the model isn't using the available space (fit is too
    # conservative). Threshold is 0.85, not the 0.9 fill target itself:
    # fit_to_view's matrices are float32, and float32(0.9) rounds to
    # ~0.89999998 -- strictly *less* than the Python double 0.9 -- so an
    # assertion pinned to the exact fill target is flaky by construction,
    # not a signal of a real bug.
    assert np.abs(viewed).max() > 0.85


def test_render_flat_quad_facing_camera():
    # Two triangles forming a quad in the XY plane, facing +Z (toward a
    # camera looking down -Z), spanning the full [-1, 1] view volume after
    # projection (render_to_rgba uses an orthographic projection for this
    # unit test's simplicity -- the real camera setup is added in a later
    # task).
    positions = np.array(
        [[-1, -1, 0], [1, -1, 0], [1, 1, 0], [-1, 1, 0]], dtype=np.float32
    )
    uvs = np.array([[0, 0], [1, 0], [1, 1], [0, 1]], dtype=np.float32)
    faces = np.array([[0, 1, 2], [0, 2, 3]], dtype=np.uint16)

    # A 2x2 texture: solid red in the bottom-left, solid blue elsewhere.
    texture = np.zeros((2, 2, 4), dtype=np.uint8)
    texture[:, :, 3] = 255
    texture[1, 0] = [255, 0, 0, 255]  # row 1 (bottom, v=0) col 0 (u=0) -> red
    texture[0, 1] = [0, 0, 255, 255]

    image = render_to_rgba(positions, uvs, faces, texture, width=64, height=64)
    assert image.shape == (64, 64, 4)
    # Bottom-left corner of the quad should sample the red texel.
    assert image[60, 4, 0] > 200
    assert image[60, 4, 2] < 50


def test_render_z_buffer_nearer_triangle_wins():
    # Two overlapping, camera-facing quads on the same XY footprint but at
    # different depths: one nearer the camera (z=-0.5, smaller z) and one
    # farther away (z=0.5). render_to_rgba's depth test treats smaller z as
    # nearer (`if z >= depth[...]: continue`) -- this pins that convention
    # down so the camera-transform task built on top of this function can
    # rely on it. One mesh, one 2x1 atlas texture (left half red for the
    # near quad, right half blue for the far quad, via per-vertex UVs),
    # faces listed far-first so a correct result can only come from the
    # depth test, not draw order.
    near_positions = np.array(
        [[-1, -1, -0.5], [1, -1, -0.5], [1, 1, -0.5], [-1, 1, -0.5]], dtype=np.float32
    )
    far_positions = np.array(
        [[-1, -1, 0.5], [1, -1, 0.5], [1, 1, 0.5], [-1, 1, 0.5]], dtype=np.float32
    )
    positions = np.concatenate([far_positions, near_positions], axis=0)

    atlas = np.zeros((1, 2, 4), dtype=np.uint8)
    atlas[0, 0] = [255, 0, 0, 255]  # left half: red (near quad's UVs point here)
    atlas[0, 1] = [0, 0, 255, 255]  # right half: blue (far quad's UVs point here)
    far_uvs = np.array([[0.5, 0], [1, 0], [1, 1], [0.5, 1]], dtype=np.float32)
    near_uvs = np.array([[0, 0], [0.5, 0], [0.5, 1], [0, 1]], dtype=np.float32)
    uvs = np.concatenate([far_uvs, near_uvs], axis=0)

    faces = np.array([[0, 1, 2], [0, 2, 3], [4, 5, 6], [4, 6, 7]], dtype=np.uint16)

    image = render_to_rgba(positions, uvs, faces, atlas, width=8, height=8)
    center = image[4, 4]
    assert center[0] > 200  # red (near quad) wins the depth test
    assert center[2] < 50  # not blue (the far quad, listed first in faces)


def test_write_png_produces_valid_png_signature(tmp_path):
    image = np.zeros((4, 4, 4), dtype=np.uint8)
    image[:, :, 3] = 255
    path = tmp_path / "out.png"
    write_png(image, path)
    data = path.read_bytes()
    assert data[:8] == b"\x89PNG\r\n\x1a\n"
