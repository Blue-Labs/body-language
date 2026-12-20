// Interactive 2D/3D Polygon Geofence Vertex Editor
export class GeofencePolygonEditor {
  constructor(canvasSelector = "#geofence-canvas", offlineQueue = null) {
    this.canvas = document.querySelector(canvasSelector);
    this.offlineQueue = offlineQueue;
    this.vertices = [
      [-84.3880, 33.7490],
      [-84.3875, 33.7490],
      [-84.3875, 33.7485],
      [-84.3880, 33.7485],
    ];
  }

  toGeoJSON() {
    return {
      type: "Polygon",
      coordinates: [[...this.vertices, this.vertices[0]]],
    };
  }
}
