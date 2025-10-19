from metafor.dsl.dsl import Server, Work, Source, Program, DependentCall, Constants
from metafor.analysis.visualize import Visualizer


# Configure server parameters: queue size, orbit size, threads
#NOTE: the first letter of an API name will be capitalized by the parser to express it as an exportable function 
#in golang. Currently, there is no support for disabling this behaviour.
server = Server(
    "52",
    api={
        "insert": Work(
            10, [DependentCall("server2", "52", "insert", Constants.CLOSED, 10, 3)]
        ),
        "get": Work(10, []),
        "put": Work(20, []),
        "list": Work(2, []),
    },
    qsize=100,
    orbit_size=20,
    thread_pool=1,
)

s2 = Server(
    "server2",
    api={"get": Work(10, []), "insert": Work(20, []), "list": Work(2, [])},
    qsize=20,
    orbit_size=5,
    thread_pool=1,
)

# Define client request behavior
src = Source("client", "insert", 9.5, timeout=3, retries=4)

# Build the request-response system
p = Program("Service52")
p.add_server(server)
p.add_source(src)
p.connect("client", "52")
