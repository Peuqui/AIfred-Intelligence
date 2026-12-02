import { Vector3 } from 'three';
import { orient2d, orient3d } from '../../libs/cdt2d.js';

// results of intersecting a pair of triangles
export const EXACT_NONE = 0;
export const EXACT_SEGMENT = 1;
export const EXACT_DEGENERATE = 2;

// result of locating a point that doesn't touch the other triangle
const NO_POINT = - 1;

// locations of a point relative to a triangle it's coplanar with
const OUTSIDE = 0;
const INSIDE = 1;
const ON_EDGE = 2;
const ON_VERTEX = 3;

const _v0 = new Vector3();
const _v1 = new Vector3();
const _v2 = new Vector3();
const _normal = new Vector3();
const _candidates = [];
const _location = { type: OUTSIDE, index: - 1 };

// Returns an id per vertex index identifying vertices at the same location. Vertices share the
// position hash id from the half edge map so vertices duplicated for other attributes are merged,
// except where distinct positions with the same hash id are used by one triangle, as happens with
// nearly coincident points from earlier operations, which get an id from their exact position.
export function getVertexIds( geometry ) {

	const hashIds = geometry.halfEdges.vertexIds;
	const { index } = geometry;
	const position = geometry.attributes.position;
	const count = position.count;

	// classes of exactly equal positions
	const exactIds = new Int32Array( count );
	const exactKeys = new Map();
	for ( let v = 0; v < count; v ++ ) {

		const key = `${ position.getX( v ) },${ position.getY( v ) },${ position.getZ( v ) }`;
		let id = exactKeys.get( key );
		if ( id === undefined ) {

			id = exactKeys.size;
			exactKeys.set( key, id );

		}

		exactIds[ v ] = id;

	}

	// find exact positions that share a hash id with another position in the same triangle
	const separate = new Uint8Array( exactKeys.size );
	const { start, count: rangeCount } = geometry.drawRange;
	const end = Math.min( index ? index.count : count, start + rangeCount );
	for ( let i = start; i + 2 < end; i += 3 ) {

		for ( let k = 0; k < 3; k ++ ) {

			const v0 = index ? index.getX( i + k ) : i + k;
			const v1 = index ? index.getX( i + ( k + 1 ) % 3 ) : i + ( k + 1 ) % 3;
			if ( hashIds[ v0 ] !== - 1 && hashIds[ v0 ] === hashIds[ v1 ] && exactIds[ v0 ] !== exactIds[ v1 ] ) {

				separate[ exactIds[ v0 ] ] = 1;
				separate[ exactIds[ v1 ] ] = 1;

			}

		}

	}

	// vertices not referenced by the half edge map get a unique id of their own, and separated
	// positions are offset past the hash ids
	const ids = new Int32Array( count );
	for ( let v = 0; v < count; v ++ ) {

		if ( hashIds[ v ] === - 1 ) {

			ids[ v ] = - v - 2;

		} else if ( separate[ exactIds[ v ] ] ) {

			ids[ v ] = count + exactIds[ v ];

		} else {

			ids[ v ] = hashIds[ v ];

		}

	}

	return ids;

}

// Vertex and triangle data for one brush in the common frame (brush A's local frame). Vertices
// with the same id share a single representative position.
class MeshContext {

	constructor( brush, matrix, intersections ) {

		const { geometry } = brush;
		this.index = geometry.index;
		this.position = geometry.attributes.position;
		this.drawRange = geometry.drawRange;
		this.vertexIds = getVertexIds( geometry );
		this.matrix = matrix;
		this.intersections = intersections;
		this.vertices = new Map();
		this.triangles = new Map();

		intersections.vertexIds = this.vertexIds;

	}

	getTriangle( face ) {

		let triangle = this.triangles.get( face );
		if ( ! triangle ) {

			const { index } = this;
			const f3 = 3 * face;
			triangle = [
				this.getVertex( index ? index.getX( f3 ) : f3 ),
				this.getVertex( index ? index.getX( f3 + 1 ) : f3 + 1 ),
				this.getVertex( index ? index.getX( f3 + 2 ) : f3 + 2 ),
			];
			this.triangles.set( face, triangle );

		}

		return triangle;

	}

	getVertex( vertexIndex ) {

		const id = this.vertexIds[ vertexIndex ];
		let vertex = this.vertices.get( id );
		if ( ! vertex ) {

			const vector = new Vector3().fromBufferAttribute( this.position, vertexIndex );
			if ( this.matrix ) {

				vector.applyMatrix4( this.matrix );

			}

			vertex = { id, vector, array: vector.toArray() };
			this.vertices.set( id, vertex );

		}

		return vertex;

	}

	// Marks every triangle with intersection points on one of its edges as split, including those
	// the half edge map doesn't connect, such as slivers with nearly coincident vertices
	markSplitEdges() {

		const { index, vertexIds, intersections, drawRange } = this;
		const { edgePoints } = intersections;
		if ( edgePoints.size === 0 ) {

			return;

		}

		// vertex ids are below twice the vertex count
		const stride = 2 * vertexIds.length;
		const splitEdges = new Set();
		for ( const key of edgePoints.keys() ) {

			const [ id0, id1 ] = key.split( '_' );
			splitEdges.add( Number( id0 ) * stride + Number( id1 ) );

		}

		const end = Math.min( index ? index.count : vertexIds.length, drawRange.start + drawRange.count );
		for ( let i = drawRange.start; i + 2 < end; i += 3 ) {

			const id0 = vertexIds[ index ? index.getX( i ) : i ];
			const id1 = vertexIds[ index ? index.getX( i + 1 ) : i + 1 ];
			const id2 = vertexIds[ index ? index.getX( i + 2 ) : i + 2 ];
			if (
				splitEdges.has( Math.min( id0, id1 ) * stride + Math.max( id0, id1 ) ) ||
				splitEdges.has( Math.min( id1, id2 ) * stride + Math.max( id1, id2 ) ) ||
				splitEdges.has( Math.min( id2, id0 ) * stride + Math.max( id2, id0 ) )
			) {

				intersections.addSplit( i / 3 );

			}

		}

	}

}

// Intersects triangle pairs from two brushes using exact orientation predicates. Every point on
// an intersection segment is identified by the features that produce it (an edge crossing a
// triangle, two edges crossing, or a vertex lying on the other mesh) so it's computed once and
// shared by every triangle that uses it on both brushes.
export class ExactIntersector {

	constructor( a, b, matrix, aIntersections, bIntersections ) {

		this.contexts = [
			new MeshContext( a, null, aIntersections ),
			new MeshContext( b, matrix, bIntersections ),
		];

		// cached locations of edges and vertices relative to triangles of the other brush
		this.locations = new Map();

		// point indices by feature key, and the edges and segments each point has been added to
		this.pointKeys = new Map();
		this.edgePointKeys = new Set();
		this.segmentPointKeys = new Set();

		// the intersection point positions, for points at a mesh vertex the vertex id on each side,
		// and the points splitting segments, shared by both intersection maps
		this.points = aIntersections.points;
		this.pointCorners = aIntersections.pointCorners;
		bIntersections.points = this.points;
		bIntersections.pointCorners = this.pointCorners;
		bIntersections.segmentPoints = aIntersections.segmentPoints;
		aIntersections.side = 0;
		bIntersections.side = 1;

	}

	// Intersects triangle faceA of brush A with faceB of brush B. Coplanar triangles and
	// intersections along more than a segment are left for the caller to handle.
	intersect( faceA, faceB ) {

		const [ contextA, contextB ] = this.contexts;
		const triangleA = contextA.getTriangle( faceA );
		const triangleB = contextB.getTriangle( faceB );
		if ( hasRepeatedVertex( triangleA ) || hasRepeatedVertex( triangleB ) ) {

			return EXACT_DEGENERATE;

		}

		// the side of each vertex relative to the other triangle's plane
		const sidesA = getSides( triangleB, triangleA );
		const sidesB = getSides( triangleA, triangleB );
		if ( isOneSided( sidesA ) || isOneSided( sidesB ) ) {

			return EXACT_NONE;

		}

		if ( isInPlane( sidesA ) || isInPlane( sidesB ) ) {

			return EXACT_DEGENERATE;

		}

		// Each triangle meets the other's plane along an interval, and the intersection segment is
		// bounded by the ends of each interval that lie within the other triangle.
		_candidates.length = 0;
		this.collectIntervalEnds( 0, faceA, sidesA, faceB );
		this.collectIntervalEnds( 1, faceB, sidesB, faceA );

		const first = _candidates[ 0 ];
		const second = _candidates.find( c => c !== first );
		const count = _candidates.filter( c => c !== first && c !== second ).length;
		if ( second === undefined ) {

			// no intersection or a single touching point
			return EXACT_NONE;

		}

		if ( count !== 0 ) {

			return EXACT_DEGENERATE;

		}

		contextA.intersections.addFaceSegment( faceA, first, second );
		contextB.intersections.addFaceSegment( faceB, first, second );
		return EXACT_SEGMENT;

	}

	// Intersects coplanar triangles faceA and faceB in 2d, registering the vertices of their overlap
	// and the parts of each triangle's edges within the other as segments. Returns EXACT_SEGMENT if
	// the triangles overlap with a nonzero area, EXACT_NONE if they don't, and EXACT_DEGENERATE if
	// the configuration can't be handled.
	intersectCoplanar( faceA, faceB ) {

		const [ contextA, contextB ] = this.contexts;
		const triangleA = contextA.getTriangle( faceA );
		const triangleB = contextB.getTriangle( faceB );
		if ( hasRepeatedVertex( triangleA ) || hasRepeatedVertex( triangleB ) ) {

			return EXACT_DEGENERATE;

		}

		// project both triangles by dropping the largest axis of triangle A's normal
		const [ i, j ] = getProjectionAxes( triangleA );
		const project = v => [ v.array[ i ], v.array[ j ] ];
		const projectedA = triangleA.map( project );
		const projectedB = triangleB.map( project );
		if ( orient2d( ...projectedA ) === 0 || orient2d( ...projectedB ) === 0 ) {

			return EXACT_DEGENERATE;

		}

		// the points along each edge of each triangle that lie within the other triangle
		const edgeLists = [ [ [], [], [] ], [ [], [], [] ] ];
		const overlap = new Set();
		const addToEdge = ( side, k, point ) => {

			edgeLists[ side ][ k ].push( point );
			overlap.add( point );

		};

		// vertices of each triangle within the other
		const triangles = [ triangleA, triangleB ];
		const projected = [ projectedA, projectedB ];
		const faces = [ faceA, faceB ];
		for ( let side = 0; side < 2; side ++ ) {

			const otherSide = 1 - side;
			for ( let k = 0; k < 3; k ++ ) {

				const vertex = triangles[ side ][ k ];
				locateProjectedPoint( projected[ side ][ k ], projected[ otherSide ], _location );
				if ( _location.type === OUTSIDE ) {

					continue;

				}

				let point;
				if ( _location.type === ON_VERTEX ) {

					point = this.getVertexPointIndex( side, vertex, triangles[ otherSide ][ _location.index ] );

				} else {

					point = this.getVertexPointIndex( side, vertex, null );
					if ( _location.type === ON_EDGE ) {

						this.addEdgePoint( otherSide, faces[ otherSide ], _location.index, point );

					}

				}

				// the vertex ends both of its edges
				addToEdge( side, k, point );
				addToEdge( side, ( k + 2 ) % 3, point );

			}

		}

		// proper crossings between the edges of the two triangles
		for ( let ka = 0; ka < 3; ka ++ ) {

			const a0 = projectedA[ ka ];
			const a1 = projectedA[ ( ka + 1 ) % 3 ];
			for ( let kb = 0; kb < 3; kb ++ ) {

				const b0 = projectedB[ kb ];
				const b1 = projectedB[ ( kb + 1 ) % 3 ];
				const o0 = Math.sign( orient2d( a0, a1, b0 ) );
				const o1 = Math.sign( orient2d( a0, a1, b1 ) );
				const o2 = Math.sign( orient2d( b0, b1, a0 ) );
				const o3 = Math.sign( orient2d( b0, b1, a1 ) );
				if ( o0 * o1 >= 0 || o2 * o3 >= 0 ) {

					continue;

				}

				let [ uA, wA ] = [ triangleA[ ka ], triangleA[ ( ka + 1 ) % 3 ] ];
				let [ uB, wB ] = [ triangleB[ kb ], triangleB[ ( kb + 1 ) % 3 ] ];
				if ( uA.id > wA.id ) {

					[ uA, wA ] = [ wA, uA ];

				}

				if ( uB.id > wB.id ) {

					[ uB, wB ] = [ wB, uB ];

				}

				const point = this.getPointIndex( `ee_${ uA.id }_${ wA.id }_${ uB.id }_${ wB.id }`, () => getLineCrossing( uA, wA, uB, wB ), null, null );
				this.addEdgePoint( 0, faceA, ka, point );
				this.addEdgePoint( 1, faceB, kb, point );
				addToEdge( 0, ka, point );
				addToEdge( 1, kb, point );

			}

		}

		// the triangles overlap if the overlap polygon has three points that aren't collinear
		const overlapPoints = [ ...overlap ].map( p => project( { array: this.points[ p ].toArray() } ) );
		let hasArea = false;
		for ( let p = 2; p < overlapPoints.length && ! hasArea; p ++ ) {

			hasArea = orient2d( overlapPoints[ 0 ], overlapPoints[ 1 ], overlapPoints[ p ] ) !== 0;

		}

		if ( ! hasArea ) {

			return EXACT_NONE;

		}

		// the parts of each triangle's edges within the other bound the overlap inside the other
		// triangle, running between consecutive points along the edge
		for ( let side = 0; side < 2; side ++ ) {

			const otherSide = 1 - side;
			const intersections = this.contexts[ otherSide ].intersections;
			for ( let k = 0; k < 3; k ++ ) {

				const list = edgeLists[ side ][ k ];
				const start = triangles[ side ][ k ].vector;
				const end = triangles[ side ][ ( k + 1 ) % 3 ].vector;
				_v0.subVectors( end, start );
				const params = [ ...new Set( list ) ]
					.map( point => [ _v1.subVectors( this.points[ point ], start ).dot( _v0 ), point ] )
					.sort( ( x, y ) => x[ 0 ] - y[ 0 ] );

				for ( let p = 1; p < params.length; p ++ ) {

					intersections.addFaceSegment( faces[ otherSide ], params[ p - 1 ][ 1 ], params[ p ][ 1 ] );

				}

			}

		}

		return EXACT_SEGMENT;

	}

	// Splits the segments on each face where they cross or where an end of one lies on another, on
	// every face that uses them, so they can be triangulated as is. Crossing segments get a new
	// shared point. Segments only meet this way where a brush intersects itself or from the nearly
	// coplanar triangles handled in 2d, as happens when nearly degenerate triangles from earlier
	// operations fold after rounding to float32.
	splitCrossingSegments() {

		const { contexts, points } = this;
		const { segmentPoints } = contexts[ 0 ].intersections;
		for ( const context of contexts ) {

			for ( const [ face, segments ] of context.intersections.faceSegments ) {

				const [ i, j ] = getProjectionAxes( context.getTriangle( face ) );
				const projected = segments.map( p => [ points[ p ].getComponent( i ), points[ p ].getComponent( j ) ] );
				for ( let s0 = 0, l = segments.length; s0 < l; s0 += 2 ) {

					const p0 = segments[ s0 ];
					const p1 = segments[ s0 + 1 ];
					const a0 = projected[ s0 ];
					const a1 = projected[ s0 + 1 ];
					for ( let s1 = s0 + 2; s1 < l; s1 += 2 ) {

						const q0 = segments[ s1 ];
						const q1 = segments[ s1 + 1 ];
						const b0 = projected[ s1 ];
						const b1 = projected[ s1 + 1 ];
						const o0 = orient2d( a0, a1, b0 );
						const o1 = orient2d( a0, a1, b1 );
						const d0 = orient2d( b0, b1, a0 );
						const d1 = orient2d( b0, b1, a1 );
						if ( Math.sign( o0 ) * Math.sign( o1 ) < 0 && Math.sign( d0 ) * Math.sign( d1 ) < 0 ) {

							const key0 = getSegmentKey( p0, p1 );
							const key1 = getSegmentKey( q0, q1 );
							const pointKey = key0 < key1 ? `x_${ key0 }_${ key1 }` : `x_${ key1 }_${ key0 }`;
							const point = this.getPointIndex( pointKey, () => _v2.lerpVectors( points[ p0 ], points[ p1 ], d0 / ( d0 - d1 ) ), null, null );
							this.addSegmentPoint( p0, p1, point );
							this.addSegmentPoint( q0, q1, point );
							continue;

						}

						// an end of one segment lying within the other splits it
						if ( o0 === 0 && isWithinSegment( a0, a1, b0 ) ) {

							this.addSegmentPoint( p0, p1, q0 );

						}

						if ( o1 === 0 && isWithinSegment( a0, a1, b1 ) ) {

							this.addSegmentPoint( p0, p1, q1 );

						}

						if ( d0 === 0 && isWithinSegment( b0, b1, a0 ) ) {

							this.addSegmentPoint( q0, q1, p0 );

						}

						if ( d1 === 0 && isWithinSegment( b0, b1, a1 ) ) {

							this.addSegmentPoint( q0, q1, p1 );

						}

					}

				}

			}

		}

		// order the points along each segment from the lower point index
		for ( const list of segmentPoints.values() ) {

			list.sort( ( x, y ) => x.t - y.t || x.pointIndex - y.pointIndex );

		}

	}

	// adds the point to the segment between points p0 and p1
	addSegmentPoint( p0, p1, point ) {

		const key = `${ getSegmentKey( p0, p1 ) }_${ point }`;
		if ( this.segmentPointKeys.has( key ) ) {

			return;

		}

		this.segmentPointKeys.add( key );

		// parameter of the point along the segment from the lower point index
		const { points } = this;
		const start = points[ Math.min( p0, p1 ) ];
		const end = points[ Math.max( p0, p1 ) ];
		_v0.subVectors( end, start );
		_v1.subVectors( points[ point ], start );
		this.contexts[ 0 ].intersections.addSegmentPoint( getSegmentKey( p0, p1 ), _v1.dot( _v0 ) / _v0.lengthSq(), point );

	}

	// adds the intersection points at the ends of the interval where triangle "face" meets the
	// plane of "otherFace" if they lie within that triangle
	collectIntervalEnds( side, face, sides, otherFace ) {

		for ( let k = 0; k < 3; k ++ ) {

			let point = NO_POINT;
			if ( sides[ k ] === 0 ) {

				point = this.getVertexPoint( side, face, k, otherFace );

			} else if ( sides[ k ] === - sides[ ( k + 1 ) % 3 ] ) {

				point = this.getEdgePoint( side, face, k, otherFace );

			}

			if ( point !== NO_POINT ) {

				_candidates.push( point );

			}

		}

	}

	// returns the intersection point for vertex k of "face", which lies on the plane of "otherFace",
	// if it's within that triangle
	getVertexPoint( side, face, k, otherFace ) {

		const { contexts, locations } = this;
		const otherSide = 1 - side;
		const vertex = contexts[ side ].getTriangle( face )[ k ];
		const key = `v${ side }_${ vertex.id }_${ otherFace }`;
		let point = locations.get( key );
		if ( point !== undefined ) {

			return point;

		}

		const otherTriangle = contexts[ otherSide ].getTriangle( otherFace );
		locateCoplanarPoint( vertex, otherTriangle, _location );
		if ( _location.type === OUTSIDE ) {

			point = NO_POINT;

		} else if ( _location.type === ON_VERTEX ) {

			// the vertices of both meshes coincide
			const otherVertex = otherTriangle[ _location.index ];
			point = this.getVertexPointIndex( side, vertex, otherVertex );

		} else {

			point = this.getVertexPointIndex( side, vertex, null );
			if ( _location.type === ON_EDGE ) {

				this.addEdgePoint( otherSide, otherFace, _location.index, point );

			}

		}

		locations.set( key, point );
		return point;

	}

	// returns the intersection point for edge k of "face", which crosses the plane of "otherFace",
	// if it's within that triangle
	getEdgePoint( side, face, k, otherFace ) {

		const { contexts, locations } = this;
		const otherSide = 1 - side;
		const triangle = contexts[ side ].getTriangle( face );
		let u = triangle[ k ];
		let w = triangle[ ( k + 1 ) % 3 ];
		if ( u.id > w.id ) {

			[ u, w ] = [ w, u ];

		}

		const key = `e${ side }_${ u.id }_${ w.id }_${ otherFace }`;
		let point = locations.get( key );
		if ( point !== undefined ) {

			return point;

		}

		// The line through the edge meets the other plane at a point within the triangle when it's
		// on the same side of every triangle edge. A zero means it meets the line of that edge.
		const otherTriangle = contexts[ otherSide ].getTriangle( otherFace );
		const o0 = Math.sign( orient3d( u.array, w.array, otherTriangle[ 0 ].array, otherTriangle[ 1 ].array ) );
		const o1 = Math.sign( orient3d( u.array, w.array, otherTriangle[ 1 ].array, otherTriangle[ 2 ].array ) );
		const o2 = Math.sign( orient3d( u.array, w.array, otherTriangle[ 2 ].array, otherTriangle[ 0 ].array ) );
		const zeros = ( o0 === 0 ? 1 : 0 ) + ( o1 === 0 ? 1 : 0 ) + ( o2 === 0 ? 1 : 0 );
		const positive = o0 > 0 || o1 > 0 || o2 > 0;
		const negative = o0 < 0 || o1 < 0 || o2 < 0;

		if ( positive && negative ) {

			point = NO_POINT;

		} else if ( zeros === 0 ) {

			// the edge crosses the triangle interior
			const pointKey = side === 0 ? `ef_${ u.id }_${ w.id }_${ otherFace }` : `fe_${ otherFace }_${ u.id }_${ w.id }`;
			point = this.getPointIndex( pointKey, () => getPlaneCrossing( u, w, otherTriangle ), null, null );

		} else if ( zeros === 1 ) {

			// the edge crosses an edge of the other mesh
			const j = o0 === 0 ? 0 : o1 === 0 ? 1 : 2;
			let otherU = otherTriangle[ j ];
			let otherW = otherTriangle[ ( j + 1 ) % 3 ];
			if ( otherU.id > otherW.id ) {

				[ otherU, otherW ] = [ otherW, otherU ];

			}

			const [ uA, wA, uB, wB ] = side === 0 ? [ u, w, otherU, otherW ] : [ otherU, otherW, u, w ];
			const pointKey = `ee_${ uA.id }_${ wA.id }_${ uB.id }_${ wB.id }`;
			point = this.getPointIndex( pointKey, () => getLineCrossing( uA, wA, uB, wB ), null, null );
			this.addEdgePoint( otherSide, otherFace, j, point );

		} else {

			// the edge passes through a vertex of the other mesh, shared by the two zero edges
			const j = o0 !== 0 ? 2 : o1 !== 0 ? 0 : 1;
			const otherVertex = otherTriangle[ j ];
			point = otherSide === 0 ?
				this.getPointIndex( `v0_${ otherVertex.id }`, () => otherVertex.vector, otherVertex.id, null ) :
				this.getPointIndex( `v1_${ otherVertex.id }`, () => otherVertex.vector, null, otherVertex.id );

		}

		if ( point !== NO_POINT ) {

			this.addEdgePoint( side, face, k, point );

		}

		locations.set( key, point );
		return point;

	}

	// returns the point index for a vertex lying on the other mesh, optionally at one of its vertices
	getVertexPointIndex( side, vertex, otherVertex ) {

		if ( otherVertex === null ) {

			return side === 0 ?
				this.getPointIndex( `v0_${ vertex.id }`, () => vertex.vector, vertex.id, null ) :
				this.getPointIndex( `v1_${ vertex.id }`, () => vertex.vector, null, vertex.id );

		}

		const [ vertexA, vertexB ] = side === 0 ? [ vertex, otherVertex ] : [ otherVertex, vertex ];
		return this.getPointIndex( `vv_${ vertexA.id }_${ vertexB.id }`, () => vertexA.vector, vertexA.id, vertexB.id );

	}

	// returns the index of the point with the given feature key, creating it if needed
	getPointIndex( key, getPosition, cornerA, cornerB ) {

		const { pointKeys, points, pointCorners } = this;
		let index = pointKeys.get( key );
		if ( index === undefined ) {

			index = points.length;
			points.push( getPosition().clone() );
			pointKeys.set( key, index );
			if ( cornerA !== null || cornerB !== null ) {

				pointCorners.set( index, [ cornerA, cornerB ] );

			}

		}

		return index;

	}

	// adds the point to edge k of "face", with the triangles using the edge marked as split later
	addEdgePoint( side, face, k, point ) {

		const context = this.contexts[ side ];
		const triangle = context.getTriangle( face );
		let u = triangle[ k ];
		let w = triangle[ ( k + 1 ) % 3 ];
		if ( u.id > w.id ) {

			[ u, w ] = [ w, u ];

		}

		const edgeKey = `${ u.id }_${ w.id }`;
		const key = `${ side }_${ edgeKey }_${ point }`;
		if ( this.edgePointKeys.has( key ) ) {

			return;

		}

		this.edgePointKeys.add( key );

		// parameter of the point along the edge from the lower id vertex
		_v0.subVectors( w.vector, u.vector );
		_v1.subVectors( this.points[ point ], u.vector );
		const t = _v1.dot( _v0 ) / _v0.lengthSq();

		context.intersections.addEdgePoint( edgeKey, t, point );

	}

	// marks every triangle using an edge with intersection points as split on both brushes
	markSplitEdges() {

		this.contexts[ 0 ].markSplitEdges();
		this.contexts[ 1 ].markSplitEdges();

	}

}

function getSegmentKey( p0, p1 ) {

	return p0 < p1 ? `${ p0 }_${ p1 }` : `${ p1 }_${ p0 }`;

}

// returns whether the 2d point "p", which is collinear with segment a -> b, lies strictly within it
function isWithinSegment( a, b, p ) {

	const dx = b[ 0 ] - a[ 0 ];
	const dy = b[ 1 ] - a[ 1 ];
	return ( p[ 0 ] - a[ 0 ] ) * dx + ( p[ 1 ] - a[ 1 ] ) * dy > 0 && ( b[ 0 ] - p[ 0 ] ) * dx + ( b[ 1 ] - p[ 1 ] ) * dy > 0;

}

function hasRepeatedVertex( triangle ) {

	return triangle[ 0 ].id === triangle[ 1 ].id || triangle[ 1 ].id === triangle[ 2 ].id || triangle[ 2 ].id === triangle[ 0 ].id;

}

// returns the side of each vertex of "triangle" relative to the plane of "plane"
function getSides( plane, triangle ) {

	const p0 = plane[ 0 ].array;
	const p1 = plane[ 1 ].array;
	const p2 = plane[ 2 ].array;
	return [
		Math.sign( orient3d( p0, p1, p2, triangle[ 0 ].array ) ),
		Math.sign( orient3d( p0, p1, p2, triangle[ 1 ].array ) ),
		Math.sign( orient3d( p0, p1, p2, triangle[ 2 ].array ) ),
	];

}

function isOneSided( sides ) {

	return sides[ 0 ] !== 0 && sides[ 0 ] === sides[ 1 ] && sides[ 1 ] === sides[ 2 ];

}

function isInPlane( sides ) {

	return sides[ 0 ] === 0 && sides[ 1 ] === 0 && sides[ 2 ] === 0;

}

// returns the two axes kept when projecting the triangle's plane by dropping the axis of the
// largest normal component, which keeps coordinates exact
function getProjectionAxes( triangle ) {

	_v0.subVectors( triangle[ 1 ].vector, triangle[ 0 ].vector );
	_v1.subVectors( triangle[ 2 ].vector, triangle[ 0 ].vector );
	_normal.crossVectors( _v0, _v1 );

	const ax = Math.abs( _normal.x );
	const ay = Math.abs( _normal.y );
	const az = Math.abs( _normal.z );
	return ax >= ay && ax >= az ? [ 1, 2 ] : ay >= az ? [ 2, 0 ] : [ 0, 1 ];

}

// locates a point lying exactly on the triangle's plane relative to the triangle
function locateCoplanarPoint( vertex, triangle, target ) {

	const [ i, j ] = getProjectionAxes( triangle );
	const project = v => [ v.array[ i ], v.array[ j ] ];
	return locateProjectedPoint( project( vertex ), triangle.map( project ), target );

}

// locates a projected point relative to a projected triangle
function locateProjectedPoint( p, triangle, target ) {

	const [ t0, t1, t2 ] = triangle;
	const orientation = Math.sign( orient2d( t0, t1, t2 ) );
	const o = [
		Math.sign( orient2d( t0, t1, p ) ),
		Math.sign( orient2d( t1, t2, p ) ),
		Math.sign( orient2d( t2, t0, p ) ),
	];

	target.index = - 1;
	if ( orientation === 0 || o.includes( - orientation ) ) {

		target.type = OUTSIDE;

	} else if ( ! o.includes( 0 ) ) {

		target.type = INSIDE;

	} else if ( o.indexOf( 0 ) === o.lastIndexOf( 0 ) ) {

		target.type = ON_EDGE;
		target.index = o.indexOf( 0 );

	} else {

		// the vertex shared by the two edges the point lies on
		target.type = ON_VERTEX;
		target.index = o[ 0 ] !== 0 ? 2 : o[ 1 ] !== 0 ? 0 : 1;

	}

	return target;

}

// returns the point where the edge u -> w crosses the triangle's plane
function getPlaneCrossing( u, w, triangle ) {

	_v0.subVectors( triangle[ 1 ].vector, triangle[ 0 ].vector );
	_v1.subVectors( triangle[ 2 ].vector, triangle[ 0 ].vector );
	_normal.crossVectors( _v0, _v1 );

	const distU = _v0.subVectors( u.vector, triangle[ 0 ].vector ).dot( _normal );
	const distW = _v1.subVectors( w.vector, triangle[ 0 ].vector ).dot( _normal );
	return _v2.lerpVectors( u.vector, w.vector, distU / ( distU - distW ) );

}

// returns the point on edge uA -> wA closest to the line through uB -> wB
function getLineCrossing( uA, wA, uB, wB ) {

	const dA = _v0.subVectors( wA.vector, uA.vector );
	const dB = _v1.subVectors( wB.vector, uB.vector );
	_normal.crossVectors( dA, dB );

	const offset = _v2.subVectors( uB.vector, uA.vector );
	const t = offset.cross( dB ).dot( _normal ) / _normal.lengthSq();
	return _v2.lerpVectors( uA.vector, wA.vector, t );

}
