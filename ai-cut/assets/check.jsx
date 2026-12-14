import React, {useLayoutEffect, useRef} from 'react';
import {Composition, registerRoot, useCurrentFrame} from 'remotion';
import {BoxGeometry, Mesh, MeshBasicMaterial, PerspectiveCamera, Scene, WebGLRenderer} from 'three';

// Deliberately high contrast. The doctor checks rendered pixels, not module imports.
const Picture = () => {
  const canvas = useRef(null);
  const frame = useCurrentFrame();
  useLayoutEffect(() => {
    const renderer = new WebGLRenderer({canvas: canvas.current, preserveDrawingBuffer: true});
    renderer.setSize(192, 108, false);
    renderer.setClearColor(0x132338);
    const camera = new PerspectiveCamera(42, 192 / 108, 0.1, 20);
    camera.position.z = 4;
    const scene = new Scene();
    const mesh = new Mesh(new BoxGeometry(1.3, 1.3, 1.3), new MeshBasicMaterial({color: 0xff583a}));
    mesh.rotation.set(0.25, frame / 12, 0.15);
    mesh.position.x = (frame - 6) * 0.25;
    scene.add(mesh);
    renderer.render(scene, camera);
    return () => {
      mesh.geometry.dispose();
      mesh.material.dispose();
      renderer.dispose();
    };
  }, [frame]);
  return <canvas width={192} height={108} ref={canvas} />;
};
registerRoot(() => (
  <Composition id="Signal" width={192} height={108} fps={30} durationInFrames={12} component={Picture} />
));
