import numpy as np

from plugin_scanner.render import render_to_rgba, write_png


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


def test_write_png_produces_valid_png_signature(tmp_path):
    image = np.zeros((4, 4, 4), dtype=np.uint8)
    image[:, :, 3] = 255
    path = tmp_path / "out.png"
    write_png(image, path)
    data = path.read_bytes()
    assert data[:8] == b"\x89PNG\r\n\x1a\n"
