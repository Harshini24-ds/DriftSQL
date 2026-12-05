"""Common bounded candidate graph helpers; these do not approve evidence."""
from collections import deque
import re

_IDENTIFIER=re.compile(r'[A-Za-z_][A-Za-z0-9_$]*\Z')


def _table(name,scope):
    parts=name.split('.') if isinstance(name,str) and '.' in name else [scope,name]
    if len(parts)!=2 or not all(isinstance(x,str) and _IDENTIFIER.fullmatch(x) for x in parts):
        raise ValueError('Invalid candidate relationship table')
    return '.'.join(parts)


def candidate_relationships(catalog):
    result={}
    for kind,key in [('STRICT_VERIFIED','strict_relationships'),('NON_STRICT_LOOKUP','non_strict_lookups')]:
        for record in catalog.get(key,()):
            child,parent=(_table(record[name],catalog['schema']) for name in ('child_table','parent_table'))
            cols=[record.get(name) for name in ('child_columns','parent_columns')]
            if (child==parent or not all(isinstance(x,(list,tuple)) and x for x in cols)
                    or len(cols[0])!=len(cols[1])
                    or not all(isinstance(x,str) and _IDENTIFIER.fullmatch(x) for names in cols for x in names)
                    or any(len(set(names))!=len(names) for names in cols)):
                raise ValueError('Invalid candidate relationship keys')
            pairs=tuple(sorted(zip(*cols,strict=True)))
            identity=(child,parent,pairs,kind)
            result[identity]=identity
    return tuple(sorted(result))


def unique_shortest_route(left,right,edges,budget=4096):
    queue=deque([(left,(left,),())])
    found,shortest,examined=[],None,0
    while queue:
        node,visited,route=queue.popleft()
        if shortest is not None and len(route)>shortest: break
        if node==right:
            found.append(route);shortest=len(route)
            if len(found)==2: return None,'ambiguous'
            continue
        if shortest is not None: continue
        for edge in edges:
            if node not in edge[:2]: continue
            other=edge[1] if node==edge[0] else edge[0]
            if other in visited: continue
            examined+=1
            if examined>budget: return None,'search_limit'
            queue.append((other,(*visited,other),(*route,edge)))
    return (found[0],None) if found else (None,'missing')
