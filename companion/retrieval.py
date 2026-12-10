"""Small hybrid retrieval: FTS5 user memory + explicit RDF edges + event log.

The OWL file is a vocabulary and a graph, not a claim of full OWL reasoning.
No graph path, URL, or user text is executed.
"""
import re
from rdflib import Graph, Namespace, RDFS

from .config import ROOT

LC = Namespace("https://example.org/living-companion#")


class Retriever:
    def __init__(self, store):
        self.store = store
        self.graph = Graph().parse(ROOT / "knowledge/world.ttl",format="turtle")

    def retrieve(self, pid, text):
        terms = list(dict.fromkeys(re.findall(r"[\w]{3,}",text.casefold())))[:16]
        query = " OR ".join('"'+term[:5]+'"*' for term in terms)
        hits = self.store.search_memories(pid,query) if query else []
        # Identity and the most recently confirmed facts must survive new chats.
        recent = self.store.memories(pid)
        identity = [row for row in recent if row["key"] in {"имя","город","интерес"}]
        memory = list({row["id"]:row for row in identity+hits+recent[:2]}.values())[:8]
        nodes = {LC.mira}
        for node,label in self.graph.subject_objects(RDFS.label):
            if any(term[:4] in str(label).casefold() for term in terms):
                nodes.add(node)
                nodes.update(self.graph.objects(node,LC.friendOf))
        graph_facts = [str(fact) for node in sorted(nodes,key=str) for fact in self.graph.objects(node,LC.fact)]
        stories = [e for e in self.store.events(pid) if e["kind"] == "story"]
        selected = stories[:2]
        for story in stories[2:]:
            if any(term in story["payload"]["text"].casefold() for term in terms):
                selected.append(story)
        return {"memories":memory,"graph_facts":graph_facts,"stories":selected[:5],"method":"FTS5 + явные RDF-связи + последние события"}
