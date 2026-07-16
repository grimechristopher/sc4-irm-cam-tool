import numpy as np

from plugin_scanner.render import downsample_rgba, fit_to_view, render_to_rgba, write_png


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
    # otherwise the fit is too conservative. 0.85, not 0.9: float32(0.9)
    # rounds to ~0.89999998, just under the Python double 0.9, so pinning
    # the assertion to the exact fill target is flaky, not meaningful.
    assert np.abs(viewed).max() > 0.85


def test_fit_to_view_centers_an_off_origin_bounding_box():
    # An asymmetric box whose bounding-box midpoint is (6, 3, 4) -- nowhere
    # near the origin. The scale-to-fit step alone can't hide a missing
    # centering step here (unlike a box already symmetric about the
    # origin, which passes the containment/fill checks above regardless of
    # whether centering ran).
    positions = np.array(
        [[x, y, z] for x in (2, 10) for y in (2, 4) for z in (2, 6)],
        dtype=np.float32,
    )
    viewed = fit_to_view(positions)

    # Undo the fixed rotation (transpose = inverse, since it's orthonormal)
    # to recover the centered-then-scaled-but-unrotated box. Its bounding
    # box can only be symmetric about the origin if the pre-rotation
    # centering step actually subtracted the bounding-box midpoint.
    yaw, pitch = np.radians(35.0), np.radians(25.0)
    cos_y, sin_y = np.cos(yaw), np.sin(yaw)
    rot_yaw = np.array(
        [[cos_y, 0, sin_y], [0, 1, 0], [-sin_y, 0, cos_y]], dtype=np.float32
    )
    cos_p, sin_p = np.cos(pitch), np.sin(pitch)
    rot_pitch = np.array(
        [[1, 0, 0], [0, cos_p, -sin_p], [0, sin_p, cos_p]], dtype=np.float32
    )
    unrotated = viewed @ rot_pitch @ rot_yaw

    assert np.allclose(unrotated.min(axis=0), -unrotated.max(axis=0), atol=1e-4)


def test_fit_to_view_degenerate_single_point_has_no_nan():
    # A zero-extent input (every vertex coincides) would divide by zero
    # under the naive scale = 0.9 / extent -- confirm the guard kicks in
    # and returns all zeros instead of NaN/inf.
    positions = np.array([[5.0, 5.0, 5.0]] * 3, dtype=np.float32)
    viewed = fit_to_view(positions)
    assert not np.any(np.isnan(viewed))
    assert np.all(viewed == 0)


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


def test_downsample_rgba_averages_a_solid_block():
    # A 4x4 solid-red opaque image downsampled by factor 2 -> 2x2, every
    # pixel should still be solid red, fully opaque (a uniform block's
    # average is itself, regardless of alpha-weighting).
    image = np.zeros((4, 4, 4), dtype=np.uint8)
    image[:, :, 0] = 255
    image[:, :, 3] = 255
    out = downsample_rgba(image, factor=2)
    assert out.shape == (2, 2, 4)
    assert (out[:, :, 0] == 255).all()
    assert (out[:, :, 3] == 255).all()


def test_downsample_rgba_alpha_weights_edge_pixels_no_dark_fringe():
    # A 2x2 block where only ONE of the 4 source pixels is opaque red; the
    # other 3 are fully transparent (default zero, i.e. transparent BLACK).
    # A naive unweighted average would drag red toward black (a dark
    # fringe); alpha-weighted averaging should keep the surviving color
    # red, just with reduced alpha reflecting partial coverage.
    image = np.zeros((2, 2, 4), dtype=np.uint8)
    image[0, 0] = [255, 0, 0, 255]
    out = downsample_rgba(image, factor=2)
    assert out.shape == (1, 1, 4)
    assert out[0, 0, 0] == 255  # red channel undiluted by the transparent black neighbors
    assert out[0, 0, 1] == 0
    assert 60 < out[0, 0, 3] < 70  # ~255/4 coverage, not fully opaque nor fully transparent


def test_write_png_produces_valid_png_signature(tmp_path):
    image = np.zeros((4, 4, 4), dtype=np.uint8)
    image[:, :, 3] = 255
    path = tmp_path / "out.png"
    write_png(image, path)
    data = path.read_bytes()
    assert data[:8] == b"\x89PNG\r\n\x1a\n"
